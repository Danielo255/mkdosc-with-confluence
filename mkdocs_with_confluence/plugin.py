"""
MkDocs plugin that exports documentation pages to Confluence using REST API.

Handles markdown conversion, page hierarchy, attachment upload,
and integrates with mkdocs build lifecycle.
"""
import time
import os
import hashlib
import sys
import re
import tempfile
import shutil
import mimetypes
import contextlib
from time import sleep
from typing import Callable
from typing import Any
from pathlib import Path
from os import environ
import mistune
from mkdocs.config import config_options
from mkdocs.plugins import BasePlugin
from mkdocs.structure.nav import Navigation
from mkdocs.config.defaults import MkDocsConfig
from mkdocs.structure.pages import Page
from mkdocs.structure.files import Files
from md2cf.confluence_renderer import ConfluenceRenderer
import requests

TEMPLATE_BODY = '<p> TEMPLATE </p>'


@contextlib.contextmanager
def nostdout() -> None:
    """Context manager to suppress standard output temporarily."""
    save_stdout = sys.stdout
    sys.stdout = DummyFile()
    yield
    sys.stdout = save_stdout


class DummyFile(object):
    """A dummy file-like object to suppress
    standard output (used with nostdout)."""
    def write(self: 'DummyFile', data: str) -> None:
        """Mock write method to suppress standard output."""
        pass


class MkdocsWithConfluence(BasePlugin):
    """
    Mkdocs plugin that automates the
     process of exporting markdown
    documentation to Atlassian
    Confluence, including handling of
    pages, attachments, and
    hierarchical structure.
    """
    _id = 0
    config_scheme = (
        ('host_url', config_options.Type(str, default=None)),
        ('space', config_options.Type(str, default=None)),
        ('parent_page_name', config_options.Type(str, default=None)),
        ('username', config_options.Type(
            str, default=environ.get('JIRA_USERNAME', None))),
        ('api_token', config_options.Type(str,
                                          default=environ.get(
                                              'CONFLUENCE_API_TOKEN',
                                              None
                                          )
                                          )),
        ('password', config_options.Type(str,
                                         default=environ.get('JIRA_PASSWORD',
                                                             None))),
        ('enabled_if_env', config_options.Type(str, default=None)),
        ('verbose', config_options.Type(bool, default=False)),
        ('debug', config_options.Type(bool, default=False)),
        ('dryrun', config_options.Type(bool, default=False)),
    )

    def __init__(self: 'MkdocsWithConfluence') -> None:
        self.enabled = True
        self.confluence_renderer = ConfluenceRenderer(use_xhtml=True)
        self.confluence_mistune = (
            mistune.Markdown(renderer=self.confluence_renderer))
        self.simple_log = False
        self.flen = 1
        self.session = requests.Session()
        self.page_attachments = {}

    def on_nav(self: 'MkdocsWithConfluence',
               nav: Navigation, config: MkDocsConfig,
               files: Files) -> None:
        MkdocsWithConfluence.tab_nav = []
        navigation_items = nav.__repr__()

        for item in navigation_items.split('\n'):
            leading_spaces = len(item) - len(item.lstrip(' '))
            spaces = leading_spaces * ' '
            if 'Page' in item:
                try:
                    self.page_title = self.__get_page_title(item)
                    if self.page_title is None:
                        raise AttributeError
                except AttributeError:
                    self.page_local_path = self.__get_page_url(item)
                    print(
                        f'WARN - Page from path '
                        f'{self.page_local_path} has no'
                        f'          entity in the '
                        f'mkdocs.yml nav section. It will be uploaded'
                        f'          to the Confluence, '
                        f'but you may not see it on the web server!'
                    )
                    self.page_local_name = self.__get_page_name(item)
                    self.page_title = self.page_local_name

                page_line = spaces + self.page_title
                MkdocsWithConfluence.tab_nav.append(page_line)
            if 'Section' in item:
                try:
                    self.section_title = self.__get_section_title(item)
                    if self.section_title is None:
                        raise AttributeError
                except AttributeError:
                    self.section_local_path = self.__get_page_url(item)
                    print(
                        f'WARN - Section from path '
                        f'{self.section_local_path} has no'
                        f'          entity in the mkdocs.yml '
                        f'nav section. It will be uploaded'
                        f'          to the Confluence, but '
                        f'you may not see it on the web server!'
                    )
                    self.section_local_name = self.__get_section_title(item)
                    self.section_title = self.section_local_name
                section_entry = spaces + self.section_title
                MkdocsWithConfluence.tab_nav.append(section_entry)

    def on_files(self: 'MkdocsWithConfluence',
                 files: Files, config: MkDocsConfig) -> None:
        pages = files.documentation_pages()
        try:
            self.flen = len(pages)
            print(f'Number of Files in directory tree: {self.flen}')
        except 0:
            print('ERR: You have no documentation pages'
                  'in the directory tree, please add at least one!')

    def on_post_template(self: 'MkdocsWithConfluence',
                         output_content: str,
                         template_name: str,
                         config: MkDocsConfig) -> None:
        if self.config['verbose'] is False and self.config['debug'] is False:
            self.simple_log = True
            print('INFO    -  Mkdocs With Confluence: '
                  'Start exporting markdown pages... (simple logging)')
        else:
            self.simple_log = False

    def on_config(self: 'MkdocsWithConfluence', config: MkDocsConfig) -> None:
        if 'enabled_if_env' in self.config:
            env_name = self.config['enabled_if_env']
            if env_name:
                self.enabled = os.environ.get(env_name) == '1'
                if not self.enabled:
                    print(
                        'WARNING - Mkdocs With Confluence: '
                        'Exporting MKDOCS pages to Confluence turned OFF: '
                        f'(set environment variable {env_name} to 1 to enable)'
                    )
                    return
                else:
                    print(
                        'INFO    -  Mkdocs With Confluence: '
                        'Exporting MKDOCS pages to Confluence '
                        f'turned ON by var {env_name}==1!'
                    )
                    self.enabled = True
            else:
                print(
                    'WARNING -  Mkdocs With Confluence: '
                    'Exporting MKDOCS pages to Confluence turned OFF: '
                    f'(set environment variable '
                    f'{env_name} to 1 to enable)'
                )
                return
        else:
            print('INFO    -  Mkdocs With Confluence: '
                  'Exporting MKDOCS pages to '
                  'Confluence turned ON by default!')
            self.enabled = True

        if self.config['dryrun']:
            print('WARNING -  Mkdocs With Confluence - DRYRUN MODE turned ON')
            self.dryrun = True
        else:
            self.dryrun = False

    def on_page_markdown(self: 'MkdocsWithConfluence',
                         markdown: str, page: Page,
                         config: MkDocsConfig, files: Files) -> str:
        MkdocsWithConfluence._id += 1
        if self.config['api_token']:
            self.session.auth = (self.config['username'],
                                 self.config['api_token'])
        else:
            self.session.auth = (self.config['username'],
                                 self.config['password'])

        if self.enabled:
            if self.simple_log is True:
                print('INFO    - Mkdocs With Confluence: '
                      'Page export progress: [', end='', flush=True)
                for i in range(MkdocsWithConfluence._id):
                    print('#', end='', flush=True)
                for step in range(self.flen - MkdocsWithConfluence._id):
                    print('-', end='', flush=True)
                print(f'] ({MkdocsWithConfluence._id} / '
                      f'{self.flen})', end='\r', flush=True)

            if self.config['debug']:
                print(f'\nDEBUG - Handling Page "{page.title}" '
                      f'(And Parent Nav Pages if necessary): \n')
            if not all(self.config_scheme):
                print('DEBUG    - ERR: YOU HAVE '
                      'EMPTY VALUES IN YOUR CONFIG. '
                      'ABORTING')
                return markdown

            try:
                if self.config['debug']:
                    print('DEBUG    - Get section first parent title...: ')
                try:

                    parent = self.__get_section_title(
                        page.ancestors[0].__repr__()
                    )
                except IndexError as e:
                    if self.config['debug']:
                        print(
                            f'DEBUG - WRN({e}): No first parent! Assuming '
                            f'DEBUG - {self.config['parent_page_name']}...'
                        )
                    parent = None
                if self.config['debug']:
                    print(f'DEBUG - {parent}')
                if not parent:
                    parent = self.config['parent_page_name']

                if self.config['parent_page_name'] is not None:
                    main_parent = self.config['parent_page_name']
                else:
                    main_parent = self.config['space']

                if self.config['debug']:
                    print('DEBUG    - Get section second parent title...: ')
                try:
                    parent1 = self.__get_section_title(
                        page.ancestors[1].__repr__()
                    )
                except IndexError as e:
                    if self.config['debug']:
                        print(
                            f'DEBUG - ERR({e}) No second parent! Assuming '
                            f'second parent is main parent: {main_parent}...'
                        )
                    parent1 = None
                if self.config['debug']:
                    print(f'{parent}')

                if not parent1:
                    parent1 = main_parent
                    if self.config['debug']:
                        print(
                            f'DEBUG - ONLY ONE '
                            f'PARENT FOUND. ASSUMING AS A '
                            f'FIRST NODE after main '
                            f'parent config {main_parent}'
                        )

                if self.config['debug']:
                    print(f'DEBUG - PARENT0: {parent}, '
                          f'PARENT1: {parent1}, '
                          f'MAIN PARENT: {main_parent}')

                tf = tempfile.NamedTemporaryFile(delete=False)
                file_handle = open(tf.name, 'w')

                attachments = []
                try:
                    for match in re.finditer(
                            r'img src="file://(.*)" s',
                            markdown
                    ):
                        if self.config['debug']:
                            print(f'DEBUG - FOUND IMAGE: {match.group(1)}')
                        attachments.append(match.group(1))
                    for match in re.finditer(
                            r'!\[[\w\. -]*\]\((?!http|file)([^\s,]*).*\)',
                            markdown):
                        file_path = match.group(1).lstrip('./\\')
                        attachments.append(file_path)

                        if self.config['debug']:
                            print(f'DEBUG - FOUND IMAGE: {file_path}')
                        attachments.append(
                            'docs/' + file_path.replace('../', ''))

                except AttributeError as e:
                    if self.config['debug']:
                        print(f'DEBUG - WARN(({e}): '
                              f' No images found in markdown. '
                              f'Proceed..')
                new_markdown = re.sub(
                    r'<img src="file:///tmp/',
                    '<p><ac:image ac:height="350">'
                    '<ri:attachment ri:filename="',
                    markdown
                )
                new_markdown = re.sub(
                    r'" style="page-break-inside: avoid;">',
                    '"/></ac:image></p>', new_markdown)
                confluence_body = self.confluence_mistune(new_markdown)
                file_handle.write(confluence_body)
                if self.config['debug']:
                    print(confluence_body)
                page_name = page.title
                new_name = ('confluence_page_' +
                            page_name.replace(' ', '_') +
                            '.html')
                shutil.copy(file_handle.name, new_name)
                file_handle.close()

                if self.config['debug']:
                    print(
                        f'\nDEBUG - UPDATING PAGE TO CONFLUENCE, DETAILS: \n'
                        f'DEBUG - HOST: {self.config['host_url']}\n'
                        f'DEBUG - SPACE: {self.config['space']}\n'
                        f'DEBUG - TITLE: {page.title}\n'
                        f'DEBUG - PARENT: {parent}\n'
                        f'DEBUG - BODY: {confluence_body}\n'
                    )

                page_id = self.find_page_id(page.title)
                if page_id is not None:
                    if self.config['debug']:
                        print(
                            f'DEBUG - JUST ONE STEP FROM '
                            f'UPDATE OF PAGE "{page.title}" \n'
                            f'DEBUG - CHECKING IF PARENT '
                            f'PAGE ON CONFLUENCE IS THE SAME AS HERE'
                        )

                    parent_name = self.find_parent_name_of_page(page.title)

                    if parent_name == parent:
                        if self.config['debug']:
                            print('DEBUG    - Parents match. Continue...')
                    else:
                        if self.config['debug']:
                            print(f'DEBUG - ERR, Parents '
                                  f'does not match: "{parent}" '
                                  f'=/= "{parent_name}" Aborting...')
                        return markdown
                    self.update_page(page.title, confluence_body)
                    for i in MkdocsWithConfluence.tab_nav:
                        if page.title in i:
                            print(f'INFO - Mkdocs With '
                                  f'Confluence: {i} *UPDATE*')
                else:
                    if self.config['debug']:
                        print(
                            f'DEBUG - PAGE: {page.title}, '
                            f'PARENT0: {parent}, '
                            f'PARENT1: {parent1}, '
                            f'MAIN PARENT: {main_parent}'
                        )
                    parent_id = self.find_page_id(parent)
                    self.wait_until(parent_id, 1, 20)
                    second_parent_id = self.find_page_id(parent1)
                    self.wait_until(second_parent_id, 1, 20)
                    main_parent_id = self.find_page_id(main_parent)
                    if not parent_id:
                        if not second_parent_id:
                            main_parent_id = self.find_page_id(main_parent)
                            if not main_parent_id:
                                print('ERR: MAIN PARENT UNKNOWN. ABORTING!')
                                return markdown

                            if self.config['debug']:
                                print(
                                    f'DEBUG - Trying to '
                                    f'ADD page "{parent1}" to '
                                    f'main parent({main_parent}) '
                                    f'ID: {main_parent_id}'
                                )
                            body = TEMPLATE_BODY.replace('TEMPLATE', parent1)
                            self.add_page(parent1, main_parent_id, body)
                            for i in MkdocsWithConfluence.tab_nav:
                                if parent1 in i:
                                    print(f'INFO - Mkdocs With '
                                          f'Confluence: {i} *NEW PAGE*')
                            time.sleep(1)

                        if self.config['debug']:
                            print(
                                f'DEBUG - Trying to ADD page "{parent}" '
                                f'to parent1({parent1}) ID: {second_parent_id}'
                            )
                        body = TEMPLATE_BODY.replace('TEMPLATE', parent)
                        self.add_page(parent, second_parent_id, body)
                        for i in MkdocsWithConfluence.tab_nav:
                            if parent in i:
                                print(f'INFO - Mkdocs With '
                                      f'Confluence: {i} *NEW PAGE*')
                        time.sleep(1)

                    if parent_id is None:
                        for i in range(11):
                            while parent_id is None:
                                try:
                                    self.add_page(page.title,
                                                  parent_id,
                                                  confluence_body)
                                except requests.exceptions.HTTPError:
                                    print(
                                        f'ERR - HTTP error on '
                                        f'adding page. It probably '
                                        f'occured due to '
                                        f'parent ID("{parent_id}") '
                                        f'page is not YET synced on '
                                        f'server. Retry nb {i}/10...'
                                    )
                                    sleep(5)
                                    parent_id = self.find_page_id(parent)
                                break

                    self.add_page(page.title, parent_id, confluence_body)

                    print(f'Trying to ADD page "{page.title}" '
                          f'to parent0({parent}) ID: {parent_id}')
                    for i in MkdocsWithConfluence.tab_nav:
                        if page.title in i:
                            print(f'INFO - Mkdocs '
                                  f'With Confluence: {i} *NEW PAGE*')

                if attachments:
                    self.page_attachments[page.title] = attachments

            except IndexError as e:
                if self.config['debug']:
                    print(f'DEBUG - ERR({e}): Exception error!')
                return markdown

        return markdown

    def on_post_page(self: 'MkdocsWithConfluence',
                     output: str, page: Page,
                     config: MkDocsConfig) -> str:
        site_dir = config.get('site_dir')
        attachments = self.page_attachments.get(page.title, [])

        if self.config['debug']:
            print(f'\nDEBUG - UPLOADING ATTACHMENTS '
                  f'TO CONFLUENCE FOR {page.title}, DETAILS: ')
            print(f'FILES: {attachments}  \n')
        for attachment in attachments:
            if self.config['debug']:
                print(f'DEBUG - looking for {attachment} in {site_dir}')
            for file_path in Path(site_dir).rglob(f'*{attachment}'):
                self.add_or_update_attachment(page.title, file_path)
        return output

    def on_page_content(self: 'MkdocsWithConfluence',
                        html: str, page: Page,
                        config: MkDocsConfig, files: Files) -> str:
        return html

    def __get_page_url(self: 'MkdocsWithConfluence', section: str) -> str:
        return re.search("url='(.*)'\\)",
                         section).group(1)[:-1] + '.md'

    def __get_page_name(self: 'MkdocsWithConfluence', section: str) -> str:
        return os.path.basename(re.search("url='(.*)'\\)",
                                          section).group(1)[:-1])

    def __get_section_name(self: 'MkdocsWithConfluence', section: str) -> str:
        if self.config['debug']:
            print(f'DEBUG - SECTION name: {section}')
        return os.path.basename(re.search("url='(.*)'\\/",
                                          section).group(1)[:-1])

    def __get_section_title(self: 'MkdocsWithConfluence', section: str) -> str:
        if self.config['debug']:
            print(f'DEBUG - SECTION title: {section}')
        try:
            response = re.search("Section\\(title='(.*)'\\)", section)
            return response.group(1)
        except AttributeError:
            name = self.__get_section_name(section)
            print(f"WRN - Section '{name}' "
                  f"doesn't exist in the mkdocs.yml nav section!")
            return name

    def __get_page_title(self: 'MkdocsWithConfluence', section: str) -> str:
        try:
            response = re.search("\\s*Page\\(title='(.*)',", section)
            return response.group(1)
        except AttributeError:
            name = self.__get_page_url(section)
            print(f"WRN - Page '{name}' "
                  f"doesn't exist in the mkdocs.yml nav section!")
            return name

    # Adapted from https://stackoverflow.com/a/3431838
    def get_file_sha1(self: 'MkdocsWithConfluence', file_path: Path) -> str:
        """Calculate the SHA-1 hash of the given file."""
        hash_sha1 = hashlib.sha1()
        with open(file_path, 'rb') as f:
            for chunk in iter(lambda: f.read(4096), b''):
                hash_sha1.update(chunk)
        return hash_sha1.hexdigest()

    def add_or_update_attachment(self: 'MkdocsWithConfluence',
                                 page_name: str, filepath: Path) -> None:
        """Add or update an attachment on a Confluence page."""
        print(f'INFO - Mkdocs With Confluence * '
              f'{page_name} *ADD/Update ATTACHMENT '
              f'if required* {filepath}')
        if self.config['debug']:
            print(f' * Mkdocs With Confluence: '
                  f'Add Attachment: PAGE NAME: '
                  f'{page_name}, FILE: {filepath}')
        page_id = self.find_page_id(page_name)
        if page_id:
            file_hash = self.get_file_sha1(filepath)
            attachment_message = f'MKDocsWithConfluence [v{file_hash}]'
            existing_attachment = self.get_attachment(page_id, filepath)
            if existing_attachment:
                file_hash_regex = re.compile(r'\[v([a-f0-9]{40})]$')
                existing_match = (file_hash_regex.search
                                  (existing_attachment['version']['message']))
                if (existing_match is not None
                        and existing_match.group(1) == file_hash):
                    if self.config['debug']:
                        print(f' * Mkdocs With Confluence * '
                              f'{page_name} * '
                              f'Existing attachment skipping * {filepath}')
                else:
                    self.update_attachment(page_id, filepath,
                                           existing_attachment,
                                           attachment_message)
            else:
                self.create_attachment(page_id, filepath, attachment_message)
        else:
            if self.config['debug']:
                print('PAGE DOES NOT EXISTS')

    def get_attachment(self: 'MkdocsWithConfluence',
                       page_id: str, filepath: Path) -> dict:
        """Retrieve an existing attachment
        from a Confluence page by filename."""
        name = os.path.basename(filepath)
        if self.config['debug']:
            print(f' * Mkdocs With Confluence: '
                  f'Get Attachment: PAGE ID: {page_id}, FILE: {filepath}')

        url = self.config['host_url'] + '/' + page_id + '/child/attachment'
        headers = {'X-Atlassian-Token': 'no-check'}  # no content-type here!
        if self.config['debug']:
            print(f'URL: {url}')

        response = self.session.get(url, headers=headers,
                                    params={
                                        'filename': name,
                                        'expand': 'version'
                                    })
        response.raise_for_status()
        with nostdout():
            response_json = response.json()
        if response_json['size']:
            return response_json['results'][0]

    def update_attachment(self: 'MkdocsWithConfluence',
                          page_id: str, filepath: Path,
                          existing_attachment: dict[str, Any],
                          message: str) -> None:
        """Update an existing attachment on a
        Confluence page if content has changed."""
        if self.config['debug']:
            print(f' * Mkdocs With Confluence: '
                  f'Update Attachment: PAGE ID: {page_id}, FILE: {filepath}')

        url = (self.config['host_url'] + '/' + page_id +
               '/child/attachment/' + existing_attachment['id'] + '/data')
        headers = {'X-Atlassian-Token': 'no-check'}  # no content-type here!

        if self.config['debug']:
            print(f'URL: {url}')

        filename = os.path.basename(filepath)

        # determine content-type
        content_type, encoding = mimetypes.guess_type(filepath)
        if content_type is None:
            content_type = 'multipart/form-data'
        files = {'file': (filename, open(Path(filepath), 'rb'),
                          content_type), 'comment': message}

        if not self.dryrun:
            response = self.session.post(url, headers=headers, files=files)
            response.raise_for_status()
            print(response.json())
            if response.status_code == 200:
                print('OK!')
            else:
                print('ERR!')

    def create_attachment(self: 'MkdocsWithConfluence',
                          page_id: str, filepath: Path,
                          message: str) -> None:
        """Create a new attachment on a Confluence page."""
        if self.config['debug']:
            print(f' * Mkdocs With Confluence: '
                  f'Create Attachment: PAGE ID: {page_id}, FILE: {filepath}')

        url = self.config['host_url'] + '/' + page_id + '/child/attachment'
        headers = {'X-Atlassian-Token': 'no-check'}  # no content-type here!

        if self.config['debug']:
            print(f'URL: {url}')

        filename = os.path.basename(filepath)

        # determine content-type
        content_type, encoding = mimetypes.guess_type(filepath)
        if content_type is None:
            content_type = 'multipart/form-data'
        files = {'file': (filename, open(filepath, 'rb'),
                          content_type), 'comment': message}
        if not self.dryrun:
            response = self.session.post(url, headers=headers, files=files)
            print(response.json())
            response.raise_for_status()
            if response.status_code == 200:
                print('OK!')
            else:
                print('ERR!')

    def find_page_id(self: 'MkdocsWithConfluence',
                     page_name: str) -> str | None:
        """Find and return the Confluence
        page ID by its name."""
        if self.config['debug']:
            print(f'INFO - * Mkdocs With Confluence: '
                  f'Find Page ID: PAGE NAME: {page_name}')
        name_confl = page_name.replace(' ', '+')
        url = (self.config['host_url'] + '?title=' + name_confl +
               '&spaceKey=' + self.config['space'] + '&expand=history')
        if self.config['debug']:
            print(f'URL: {url}')
        response = self.session.get(url)
        response.raise_for_status()
        with nostdout():
            response_json = response.json()
        if response_json['results']:
            if self.config['debug']:
                print(f'ID: {response_json['results'][0]['id']}')
            return response_json['results'][0]['id']
        else:
            if self.config['debug']:
                print('PAGE DOES NOT EXIST')
            return None

    def add_page(self: 'MkdocsWithConfluence',
                 page_name: str, parent_page_id: str,
                 page_content_in_storage_format: str) -> None:
        """Create a new Confluence page under the given parent."""
        print(f'INFO - * '
              f'Mkdocs With Confluence: {page_name} - *NEW PAGE*')

        if self.config['debug']:
            print(f' * Mkdocs With Confluence: '
                  f'Adding Page: PAGE NAME: {page_name}, '
                  f'parent ID: {parent_page_id}')
        url = self.config['host_url'] + '/'
        if self.config['debug']:
            print(f'URL: {url}')
        headers = {'Content-Type': 'application/json'}
        space = self.config['space']
        data = {
            'type': 'page',
            'title': page_name,
            'space': {'key': space},
            'ancestors': [{'id': parent_page_id}],
            'body': {'storage': {'value': page_content_in_storage_format,
                                 'representation': 'storage'}},
        }
        if self.config['debug']:
            print(f'DATA: {data}')
        if not self.dryrun:
            response = self.session.post(url, json=data, headers=headers)
            response.raise_for_status()
            if response.status_code == 200:
                if self.config['debug']:
                    print('OK!')
            else:
                if self.config['debug']:
                    print('ERR!')

    def update_page(self: 'MkdocsWithConfluence',
                    page_name: str,
                    page_content_in_storage_format: str) -> None:
        """Update an existing Confluence page with new content."""
        page_id = self.find_page_id(page_name)
        print(f'INFO - * '
              f'Mkdocs With Confluence: {page_name} - *UPDATE*')
        if self.config['debug']:
            print(f' * Mkdocs With Confluence: '
                  f'Update PAGE ID: {page_id}, PAGE NAME: {page_name}')
        if page_id:
            page_version = self.find_page_version(page_name)
            page_version = page_version + 1
            url = self.config['host_url'] + '/' + page_id
            if self.config['debug']:
                print(f'URL: {url}')
            headers = {'Content-Type': 'application/json'}
            space = self.config['space']
            data = {
                'id': page_id,
                'title': page_name,
                'type': 'page',
                'space': {'key': space},
                'body': {'storage': {'value': page_content_in_storage_format,
                                     'representation': 'storage'}},
                'version': {'number': page_version},
            }

            if not self.dryrun:
                response = self.session.put(url, json=data, headers=headers)
                response.raise_for_status()
                if response.status_code == 200:
                    if self.config['debug']:
                        print('OK!')
                else:
                    if self.config['debug']:
                        print('ERR!')
        else:
            if self.config['debug']:
                print('PAGE DOES NOT EXIST YET!')

    def find_page_version(self: 'MkdocsWithConfluence',
                          page_name: str) -> int | None:
        """Find and return the version number
        of the specified Confluence page."""
        if self.config['debug']:
            print(f'INFO - * Mkdocs With Confluence: '
                  f'Find PAGE VERSION, PAGE NAME: {page_name}')
        name_confl = page_name.replace(' ', '+')
        url = (self.config['host_url'] + '?title=' + name_confl +
               '&spaceKey=' + self.config['space'] + '&expand=version')
        response = self.session.get(url)
        response.raise_for_status()
        with nostdout():
            response_json = response.json()
        if response_json['results'] is not None:
            if self.config['debug']:
                print(f'VERSION: '
                      f'{response_json['results'][0]['version']['number']}')
            return response_json['results'][0]['version']['number']
        else:
            if self.config['debug']:
                print('PAGE DOES NOT EXISTS')
            return None

    def find_parent_name_of_page(self: 'MkdocsWithConfluence',
                                 name: str) -> str | None:
        """Find and return the name of the
        parent page for the given page name."""
        if self.config['debug']:
            print(f'INFO - * Mkdocs With Confluence: '
                  f'Find PARENT OF PAGE, PAGE NAME: {name}')
        idp = self.find_page_id(name)
        url = self.config['host_url'] + '/' + idp + '?expand=ancestors'

        response = self.session.get(url)
        response.raise_for_status()
        with nostdout():
            response_json = response.json()
        if response_json:
            if self.config['debug']:
                print(f'PARENT NAME: '
                      f'{response_json['ancestors'][-1]['title']}')
            return response_json['ancestors'][-1]['title']
        else:
            if self.config['debug']:
                print('PAGE DOES NOT HAVE PARENT')
            return None

    def wait_until(self: 'MkdocsWithConfluence',
                   condition: Callable[[], bool],
                   interval: float = 0.1,
                   timeout: int = 1) -> None:
        """Wait until the condition becomes
        True or timeout is reached."""
        start = time.time()
        while not condition and time.time() - start < timeout:
            time.sleep(interval)
