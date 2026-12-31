#!/bin/sh
set -eu
cd "$(dirname "$0")"
command -v sftp >/dev/null
python -c 'import asyncssh'
python -m unittest discover -v
node browser.cjs
node mapping-browser.cjs
node workflow-browser.cjs
node review-browser.cjs
node accounts-browser.cjs
