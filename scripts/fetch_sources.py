"""Download the upstream data used to build the dictionary.

This is optional: the repository already contains a built data/sep.db.  Run it
when you want to refresh the SEP-CN snapshot and the SEP table of contents.
"""
from __future__ import annotations

import argparse
import shutil
import urllib.request
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SOURCE = BASE / 'source'
ZIP_URL = 'https://codeload.github.com/Rivensa/SEP-CN/zip/refs/heads/main'
CONTENTS_URL = 'https://plato.stanford.edu/contents.html'
UA = 'SEP-Dict local personal dictionary builder'


def download(url: str, dest: Path) -> None:
    print('downloading', url)
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    with urllib.request.urlopen(req, timeout=120) as resp, dest.open('wb') as out:
        shutil.copyfileobj(resp, out)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--force', action='store_true', help='Re-download even if the files exist.')
    args = parser.parse_args()
    SOURCE.mkdir(parents=True, exist_ok=True)
    extracted = SOURCE / 'SEP-CN-main'
    zip_path = SOURCE / 'SEP-CN-main.zip'
    if args.force or not extracted.exists():
        if args.force or not zip_path.exists():
            download(ZIP_URL, zip_path)
        print('extracting', zip_path)
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(SOURCE)
    if args.force or not (SOURCE / 'sep-contents.html').exists():
        download(CONTENTS_URL, SOURCE / 'sep-contents.html')
    print('source ready:', extracted)
    print('official contents:', SOURCE / 'sep-contents.html')


if __name__ == '__main__':
    main()
