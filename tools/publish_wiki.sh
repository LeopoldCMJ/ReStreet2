#!/bin/sh
# Publishes docs/wiki/ to the GitHub wiki (it replaces the wiki's pages). GitHub only offers wikis on private repositories with a paid
# plan, so this runs once the repository is public and its first wiki page has been created in the browser.
set -e
root=$(cd "$(dirname "$0")/.." && pwd)
repo=${1:-git@github.com:antpln/ReStreet2.wiki.git}
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
git clone -q "$repo" "$tmp/wiki"
find "$tmp/wiki" -mindepth 1 -maxdepth 1 ! -name .git -exec rm -rf {} +
cp "$root"/docs/wiki/*.md "$tmp/wiki/"
cd "$tmp/wiki"
git add -A
git diff --cached --quiet && { echo "the wiki is already up to date"; exit 0; }
git commit -qm "Wiki from $(git -C "$root" rev-parse --short HEAD)"
git push -q
echo "wiki published"
