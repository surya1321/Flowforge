"""Check a synthetic time file and crosswalk, then optionally publish a new local profile."""
import argparse
import csv
import io
import json
import os
import sys
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile

from payroll import GROUPS, SOURCE, Invalid, identifier, parse, read_source, require, transform

# Deliberately case-sensitive. A heading never matches based on a row's values.
HEADINGS = {
    **{key: key for key in SOURCE},
    'EntryID': 'entry', 'Badge': 'worker', 'WorkDate': 'day', 'PayCode': 'code',
    'Dept': 'department', 'Site': 'location', 'Quantity': 'hours',
    'ManagerApproved': 'approved', 'PeriodEnd': 'period', 'PayrollSignedOff': 'signed_off',
}


def column_aliases(text):
    try:
        header = next(csv.reader(io.StringIO(text.removeprefix('\ufeff'), newline=''), strict=True), [])
    except csv.Error as exc:
        raise Invalid('Malformed time file header.') from exc
    names = {}
    for position, heading in enumerate(header, 1):
        key = HEADINGS.get(heading)
        require(key, f'Unknown time column at position {position}.')
        require(key not in names, f'Ambiguous time columns for {key}.')
        names[key] = heading
    missing = sorted(set(SOURCE) - names.keys())
    require(not missing, 'Missing time columns: ' + ', '.join(missing))
    return {k: v for k, v in names.items() if k != v}


def crosswalk(text):
    mapping = {group: {} for group in GROUPS.values()}
    employee_targets = set()
    for line, row in enumerate(parse(text, ['group', 'source', 'target']), 2):
        group, key, value = row['group'], row['source'], row['target']
        require(group in mapping, f'Unknown crosswalk group at record {line}.')
        require(identifier(key) and identifier(value), f'Invalid crosswalk ID at record {line}.')
        require(key not in mapping[group], f'Duplicate crosswalk source in {group} at record {line}.')
        if group == 'workers':
            require(value not in employee_targets, f'Duplicate employee target at record {line}.')
            employee_targets.add(value)
        mapping[group][key] = value
    return mapping


def assess(source, lookup):
    aliases = column_aliases(source)
    mapping = crosswalk(lookup)
    rows, hours = read_source(source, aliases)
    run = {'rows': rows}
    transform(run, mapping)
    issues = Counter(error for row in rows for error in row['errors'])
    missing = {group: len({r[field] for r in rows} - mapping[group].keys())
               for field, group in GROUPS.items()}
    report = dict(entries=len(rows), hours=hours, valid=run['valid'],
                  blocked=len(rows) - run['valid'], issues=dict(issues),
                  missing_sources=missing, aliases=aliases)
    return {'aliases': aliases, 'mapping': mapping}, report


def read_csv(path, limit):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        text = stream.read(limit + 1)
    require(len(text) <= limit, f'CSV exceeds {limit:,} characters.')
    return text


def publish(path, profile):
    # Link the complete private file into place. An existing path, including
    # a symlink, cannot be overwritten even by concurrent compilers.
    with NamedTemporaryFile(dir=path.parent, mode='w', encoding='utf-8') as temp:
        json.dump(profile, temp, sort_keys=True, indent=2)
        temp.write('\n')
        temp.flush()
        os.fsync(temp.fileno())
        os.link(temp.name, path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('time', type=Path)
    parser.add_argument('crosswalk', type=Path)
    parser.add_argument('--output', type=Path, help='Create a new JSON profile only after all checks pass')
    args = parser.parse_args()
    try:
        profile, report = assess(read_csv(args.time, 500_000), read_csv(args.crosswalk, 1_000_000))
        print(json.dumps(report, sort_keys=True, indent=2))
        if report['blocked']:
            print('Resolve blocked entries before creating a profile.', file=sys.stderr)
            return 1
        if args.output is not None:
            publish(args.output, profile)
        return 0
    except FileExistsError:
        print('Output already exists. Choose a new profile path.', file=sys.stderr)
    except (OSError, ValueError) as exc:
        print(f'Profile unavailable. {exc}', file=sys.stderr)
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
