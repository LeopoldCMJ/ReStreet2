#!/bin/sh
# Copies the pinned restreet release (a git tag of this repository) into the app's resources: the launcher always
# runs the release it was made with. Result: launcher/resources/restreet (with .restreet-tag holding the tag).
#
#   sh scripts/stage_restreet.sh            # the tag in launcher/restreet-tag.txt
#   sh scripts/stage_restreet.sh v0.2.0     # another tag (for a try; pin it in restreet-tag.txt to release it)
#   sh scripts/stage_restreet.sh HEAD       # the current commit, for testing a build before tagging
set -eu

here="$(cd "$(dirname "$0")/.." && pwd)"
repo="$(cd "$here/.." && pwd)"
tag="${1:-$(tr -d ' \n\r' < "$here/restreet-tag.txt")}"
out="$here/resources/restreet"
[ -n "$tag" ] || { echo "no tag (launcher/restreet-tag.txt is empty)" >&2; exit 1; }

if ! git -C "$repo" rev-parse -q --verify "$tag^{commit}" >/dev/null; then
    echo "fetching tag $tag"
    git -C "$repo" fetch --depth 1 origin "refs/tags/$tag:refs/tags/$tag"
fi
commit="$(git -C "$repo" rev-parse "$tag^{commit}")"

if [ -n "${RESTREET_EXPECT_COMMIT:-}" ] && [ "$RESTREET_EXPECT_COMMIT" != "$commit" ]; then
    echo "Expected runtime $RESTREET_EXPECT_COMMIT, found $commit" >&2
    exit 1
fi

rm -rf "$out"
mkdir -p "$out"
# Everything the restreet command uses; not the launcher itself, nor CI files.
git -C "$repo" -c core.autocrlf=false archive --format=tar "$commit" -- . ':(exclude)launcher' ':(exclude).github' | tar -x -C "$out"
[ -f "$out/restreet" ] || { echo "$tag has no restreet script" >&2; exit 1; }
chmod 755 "$out/restreet"
# A branch or HEAD is no release: name it after its commit so the launcher still sees a change and builds again.
if git -C "$repo" rev-parse -q --verify "refs/tags/$tag" >/dev/null; then label="$tag"; else label="dev-$(git -C "$repo" rev-parse --short "$commit")"; fi
printf '%s\n' "$label" > "$out/.restreet-tag"
printf '%s\n' "$label" > "$out/VERSION"      # what `restreet version` reports outside a Git checkout
printf '%s\n' "$commit" > "$out/.restreet-commit"
echo "restreet $label ($commit) -> $out ($(du -sh "$out" | awk '{print $1}'))"
