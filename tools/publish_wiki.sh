#!/bin/sh
# Publishes docs/wiki/ to the GitHub wiki (unrelated pages are preserved). GitHub only offers wikis on private repositories with a paid
# plan, so this runs once the repository is public and its first wiki page has been created in the browser.
set -e
root=$(cd "$(dirname "$0")/.." && pwd)
repo=${1:-git@github.com:antpln/ReStreet2.wiki.git}
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
git clone -q "$repo" "$tmp/wiki"
for page in "$root"/docs/wiki/*.md; do
    sed -E 's/\]\(([A-Za-z0-9_-]+)\.md([#)]|$)/](\1\2/g' "$page" > "$tmp/wiki/$(basename "$page")"
done
cd "$tmp/wiki"
git add -A
git diff --cached --quiet && { echo "the wiki is already up to date"; exit 0; }
git commit -qm "Wiki from $(git -C "$root" rev-parse --short HEAD)"
git push -q
echo "wiki published"
