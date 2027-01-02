"""Local field-name classifier. No employee values, approved mappings or network."""
from collections import Counter
from math import log, sqrt
import re


# Different adapters use different canonical words for the same field role.
ROLES = {
    'worker': ('worker', 'badge', 'employee', 'person'),
    'entry': ('entry', 'id', 'ref'),
    'day': ('day', 'date', 'workDate'),
    'earning': ('code', 'payCode', 'earning'),
    'department': ('department', 'team', 'cost_center'),
    'location': ('location', 'site'),
}

# Synthetic labelled examples, one vocabulary shared by the four adapters.
TRAINING = {
    'worker': 'employeeNumber employeeKey personnelIdentifier associateId staffNumber '
              'personId workerIdentifier badgeId payrollEmployeeId',
    'entry': 'recordId timeRecordId timeEntryNumber shiftKey earningLineId rowReference',
    'day': 'workedDate attendanceDay serviceDate shiftDate timeEntryDate calendarDay',
    'earning': 'earningsType earningCode payType wageCode payrollCode compensationCode',
    'department': 'departmentCode teamNumber departmentId divisionCode costCentreId orgUnitCode',
    'location': 'workLocation siteCode branchId facilityNumber locationId workSiteCode',
}


def features(name):
    split = re.sub(r'([A-Z]+)([A-Z][a-z])', r'\1 \2', name)
    split = re.sub(r'([a-z])([A-Z])', r'\1 \2', split)
    equivalents = {'identifier':'id', 'number':'id', 'key':'id', 'reference':'id',
                   'center':'centre', 'day':'date'}
    words = [equivalents.get(w,w) for w in re.findall('[a-z]+', split.lower())]
    # Character trigrams add partial-word overlap to the whole-word features.
    result = {'word:' + w for w in words}
    for word in words:
        padded = '^' + word + '$'
        result.update(padded[i:i+3] for i in range(len(word)))
    return sorted(result)


def fit():
    samples = [(role, name, features(name))
               for role, names in TRAINING.items() for name in names.split()]
    counts = Counter(f for _, _, row in samples for f in row)
    idf = {f: 1 + log((1 + len(samples)) / (1 + count)) for f, count in counts.items()}
    return idf, [(role, name, vector(row, idf)) for role, name, row in samples]


def vector(row, idf):
    weighted = {f: idf.get(f, 4.0) for f in row}
    norm = sqrt(sum(v*v for v in weighted.values()))
    return {f: w/norm for f, w in weighted.items()}


IDF, NEIGHBORS = fit()
VOCABULARY = {
    role: {f for label, _, sample in NEIGHBORS if label == role for f in sample if f.startswith('word:')}
    for role in TRAINING
}


def classify(name):
    """Predict a field role by the nearest labelled name in TF-IDF space."""
    if not re.fullmatch('[A-Za-z_.-]{1,40}', name):
        return None
    x = vector(features(name), IDF)
    best = {}
    for role, example, training in NEIGHBORS:
        score = sum(x.get(f, 0) * v for f, v in training.items())
        if role not in best or score > best[role][0]:
            best[role] = (score, example)
    first, second = sorted(best, key=lambda role: best[role][0], reverse=True)[:2]
    score, example = best[first]
    if score < .53 or score - best[second][0] < .12:
        return None
    # Reject unknown qualifiers and mixed roles even when the score is high.
    words = {f for f in x if f.startswith('word:')}
    if not words <= VOCABULARY[first]:
        return None
    return first, example


def annotate(fields, ambiguous):
    """Attach advice only to empty selections. Never write the wire name."""
    used = {field['wire'] for field in fields if field['wire']}
    candidates = {}
    for field in fields:
        if field['basis'] != 'Choose' or field['key'] in ambiguous:
            continue
        for name in field['choices']:
            if name in used:
                continue
            if name not in candidates:
                candidates[name] = classify(name)
        compatible = [(name, result[1]) for name, result in candidates.items()
                      if result and field['key'] in ROLES[result[0]] and name in field['choices']]
        if len(compatible) == 1:
            name, example = compatible[0]
            field['suggestion'] = dict(name=name, example=example)
