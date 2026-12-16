//! Semantic versions (semver.org 2.0) and version ranges: the same rules as tools/semver.py, checked against the same
//! vectors (tests/data/semver_vectors.json). Strict parsing for what new releases and mods declare, `lenient` for tags and
//! older mod versions ("v1.2", "0.1").
#![allow(dead_code)] // ranges and strict comparison serve mod and runtime compatibility (Beta 1 phases 3 and 4)

use std::cmp::Ordering;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Version {
    pub major: u64,
    pub minor: u64,
    pub patch: u64,
    pub pre: Vec<String>,
    pub build: Vec<String>,
}

fn ident_ok(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
}

fn number(s: &str, leading_zero: bool) -> Option<u64> {
    if s.is_empty() || !s.bytes().all(|b| b.is_ascii_digit()) || (!leading_zero && s.len() > 1 && s.starts_with('0')) {
        return None;
    }
    s.parse().ok()
}

fn idents(s: Option<&str>, numeric_no_zero: bool) -> Option<Vec<String>> {
    let Some(s) = s else { return Some(Vec::new()) };
    let parts: Vec<String> = s.split('.').map(str::to_string).collect();
    let ok = parts.iter().all(|p| {
        ident_ok(p) && !(numeric_no_zero && p.len() > 1 && p.starts_with('0') && p.bytes().all(|b| b.is_ascii_digit()))
    });
    ok.then_some(parts)
}

/// Splits "core-pre+build"; the pre-release starts at the first '-' before any '+'.
fn split(t: &str) -> (&str, Option<&str>, Option<&str>) {
    let (rest, build) = match t.split_once('+') {
        Some((r, b)) => (r, Some(b)),
        None => (t, None),
    };
    match rest.split_once('-') {
        Some((c, p)) => (c, Some(p), build),
        None => (rest, None, build),
    }
}

/// MAJOR.MINOR.PATCH[-pre][+build], no leading zeros, no "v". None when it is no such version.
pub fn parse(text: &str) -> Option<Version> {
    let (core, pre, build) = split(text);
    let nums: Vec<&str> = core.split('.').collect();
    if nums.len() != 3 {
        return None;
    }
    Some(Version {
        major: number(nums[0], false)?,
        minor: number(nums[1], false)?,
        patch: number(nums[2], false)?,
        pre: idents(pre, true)?,
        build: idents(build, false)?,
    })
}

/// Tags and older versions: "v1.2.3", "1.2", "V2", "1.2-rc.1"; missing numbers are 0. None when it is no version.
pub fn lenient(text: &str) -> Option<Version> {
    let t = text.trim();
    let t = t.strip_prefix(['v', 'V']).unwrap_or(t);
    let (core, pre, build) = split(t);
    let nums: Vec<&str> = core.split('.').collect();
    if nums.len() > 3 {
        return None;
    }
    let part = |i: usize| nums.get(i).map_or(Some(0), |p| number(p, true));
    Some(Version { major: part(0)?, minor: part(1)?, patch: part(2)?, pre: idents(pre, false)?, build: idents(build, false)? })
}

fn cmp_ident(a: &str, b: &str) -> Ordering {
    let num = |s: &str| s.bytes().all(|b| b.is_ascii_digit());
    match (num(a), num(b)) {
        // digits only: compare as numbers (lenient ones may be long or carry zeros)
        (true, true) => {
            let (a, b) = (a.trim_start_matches('0'), b.trim_start_matches('0'));
            a.len().cmp(&b.len()).then_with(|| a.cmp(b))
        }
        (true, false) => Ordering::Less,
        (false, true) => Ordering::Greater,
        _ => a.cmp(b),
    }
}

/// Semantic-version precedence: a release sorts after its pre-releases, build metadata is ignored.
pub fn cmp(a: &Version, b: &Version) -> Ordering {
    (a.major, a.minor, a.patch).cmp(&(b.major, b.minor, b.patch)).then_with(|| match (a.pre.is_empty(), b.pre.is_empty()) {
        (true, true) => Ordering::Equal,
        (true, false) => Ordering::Greater,
        (false, true) => Ordering::Less,
        _ => {
            for (x, y) in a.pre.iter().zip(&b.pre) {
                let o = cmp_ident(x, y);
                if o != Ordering::Equal {
                    return o;
                }
            }
            a.pre.len().cmp(&b.pre.len())
        }
    })
}

/// Both strict; None when either is no version.
pub fn compare(a: &str, b: &str) -> Option<Ordering> {
    Some(cmp(&parse(a)?, &parse(b)?))
}

/// The comparators of a range ("*": none). None when it is no range.
pub fn parse_range(text: &str) -> Option<Vec<(&'static str, Version)>> {
    let words: Vec<&str> = text.split_whitespace().collect();
    if words.is_empty() {
        return None;
    }
    if words == ["*"] {
        return Some(Vec::new());
    }
    words
        .iter()
        .map(|w| {
            let op = [">=", "<=", ">", "<", "="].into_iter().find(|o| w.starts_with(o));
            let v = parse(&w[op.map_or(0, str::len)..])?;
            Some((op.unwrap_or("="), v))
        })
        .collect()
}

/// Whether version is in range (tools/semver.py `satisfies`): every comparator holds, and a pre-release only matches
/// a range that names a pre-release of the same MAJOR.MINOR.PATCH. None when either is invalid.
pub fn satisfies(version: &str, range: &str) -> Option<bool> {
    let v = parse(version)?;
    let comparators = parse_range(range)?;
    let same = |c: &Version| (c.major, c.minor, c.patch) == (v.major, v.minor, v.patch);
    if !v.pre.is_empty() && !comparators.is_empty() && !comparators.iter().any(|(_, c)| !c.pre.is_empty() && same(c)) {
        return Some(false);
    }
    Some(comparators.iter().all(|(op, c)| {
        let o = cmp(&v, c);
        match *op {
            ">=" => o != Ordering::Less,
            ">" => o == Ordering::Greater,
            "<=" => o != Ordering::Greater,
            "<" => o == Ordering::Less,
            _ => o == Ordering::Equal,
        }
    }))
}

impl std::fmt::Display for Version {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}.{}.{}", self.major, self.minor, self.patch)?;
        if !self.pre.is_empty() {
            write!(f, "-{}", self.pre.join("."))?;
        }
        if !self.build.is_empty() {
            write!(f, "+{}", self.build.join("."))?;
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::Value;

    /// The vectors tools/semver.py is tested with: both sides decide the same.
    #[test]
    fn semver_vectors() {
        let v: Value = serde_json::from_str(include_str!("../../../tests/data/semver_vectors.json")).unwrap();
        let strs = |x: &Value| x.as_array().unwrap().iter().map(|s| s.as_str().unwrap().to_string()).collect::<Vec<_>>();
        for s in strs(&v["parse"]["valid"]) {
            assert_eq!(parse(&s).map(|p| p.to_string()), Some(s.clone()), "valid {s:?}");
        }
        for s in strs(&v["parse"]["invalid"]) {
            assert_eq!(parse(&s), None, "invalid {s:?}");
        }
        for c in v["compare"].as_array().unwrap() {
            let (a, b, want) = (c[0].as_str().unwrap(), c[1].as_str().unwrap(), c[2].as_i64().unwrap());
            let want = want.cmp(&0);
            assert_eq!(compare(a, b), Some(want), "compare {a} {b}");
            assert_eq!(compare(b, a), Some(want.reverse()), "compare {b} {a}");
        }
        for c in v["satisfies"].as_array().unwrap() {
            let (ver, range, want) = (c[0].as_str().unwrap(), c[1].as_str().unwrap(), c[2].as_bool().unwrap());
            assert_eq!(satisfies(ver, range), Some(want), "{ver} in {range:?}");
        }
        for r in strs(&v["invalid_ranges"]) {
            assert_eq!(satisfies("1.0.0", &r), None, "range {r:?}");
        }
        for c in v["legacy"].as_array().unwrap() {
            let (text, want) = (c[0].as_str().unwrap(), c[1].as_str());
            assert_eq!(lenient(text).map(|p| p.to_string()).as_deref(), want, "legacy {text:?}");
        }
        for c in v["legacy_compare"].as_array().unwrap() {
            let (a, b) = (lenient(c[0].as_str().unwrap()).unwrap(), lenient(c[1].as_str().unwrap()).unwrap());
            let want = c[2].as_i64().unwrap().cmp(&0);
            assert_eq!(cmp(&a, &b), want, "legacy compare {c}");
            assert_eq!(cmp(&b, &a), want.reverse(), "legacy compare {c} reversed");
        }
    }
}
