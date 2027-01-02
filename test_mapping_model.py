"""Offline evaluation and safety checks for local field advice."""
import json
import unittest
from unittest.mock import patch

from mapping_model import TRAINING, classify, features
from spec_builder import design, example_document
from payroll import Invalid

# Never fit the model on these names. Count declined suggestions separately.
EVALUATION = {
    'worker': 'PayrollStaffId AssociateKey PersonnelNumber CompanyWorkerId ERPUser',
    'entry': 'TimeRowId RecordIdentifier ShiftLineKey BookingReference RecordSequence',
    'day': 'EntryDay CalendarDate WorkedEntryDay JobDate PayrollDate',
    'earning': 'CompensationType PayrollType EarningsCode EarningCategory CompensationPayCode',
    'department': 'DepartmentKey OrgUnitId DivisionNumber CostCentreCode AccountingUnit',
    'location': 'LocationKey WorkBranchId FacilityCode BuildingNumber WorkSiteNumber',
}


def evaluate():
    names = {name for row in TRAINING.values() for name in row.split()}
    seen = {tuple(features(name)) for name in names}
    counts = dict(right=0, wrong=0, declined=0, new_vectors=0, new_right=0)
    for role, group in EVALUATION.items():
        for name in group.split():
            assert name not in names
            novel = tuple(features(name)) not in seen
            counts['new_vectors'] += novel
            guess = classify(name)
            if not guess:
                counts['declined'] += 1
            elif guess[0] == role:
                counts['right'] += 1
                counts['new_right'] += novel
            else:
                counts['wrong'] += 1
    return counts


def analyze(source_fields=None, target_fields=None, source='time', target='batch', **extra):
    def spec(adapter, port, fields):
        return json.dumps(example_document(adapter, port, spec={'fields':fields or {}}))
    return design(dict(source=spec(source,18081,source_fields),
                       target=spec(target,18082,target_fields),**extra))


def by_key(result, side, key):
    return next(row for row in result[side]['fields'] if row['key'] == key)


class MappingTest(unittest.TestCase):
    def test_evaluation(self):
        counts = evaluate()
        self.assertEqual(counts['wrong'],0,counts)
        self.assertGreaterEqual(counts['right'],15,counts)
        self.assertGreaterEqual(counts['new_right'],6,counts)
        self.assertEqual(sum(counts[k] for k in ('right','wrong','declined')),30)

    def test_generic_identifier_suffix_must_not_dominate_role(self):
        self.assertEqual(classify('SiteIdentifier')[0],'location')
        self.assertEqual(classify('EmployeeIdentifier')[0],'worker')

    def test_sensitive_and_unknown_terms_declined(self):
        for name in ('employeeName','employeeNumberLast4','employeeDOB','employeeNumberBank',
                     'EmployeeAccount','ManagerEmployeeId','EmployeeAddress','EmployeeEmail',
                     'StaffRoutingCode','ShiftApproval','WorkerStatus','TimeRecordDay',
                     'PayrollLineKey','WorkerHours','UnknownIdentifier','ExternalRef9'):
            with self.subTest(name=name):
                self.assertIsNone(classify(name))

    def test_example_stays_blocked_until_each_choice_is_explicit(self):
        with patch('socket.socket.connect',side_effect=AssertionError('Network forbidden')):
            report = design({'example':'suggestions'})
        self.assertIsNone(report['registry'])
        self.assertEqual(len(report['issues']),4)
        choices = {'source': {'worker':'EmployeeIdentifier','day':'WorkedDay'},
                   'target': {'cost_center':'DepartmentNumber','site':'WorkSiteId'}}
        for side, fields in choices.items():
            for key, candidate in fields.items():
                field = by_key(report,side,key)
                self.assertEqual(field['suggestion']['name'],candidate)
                self.assertIsNone(field['wire'])
                self.assertEqual(field['basis'],'Choose')
        ready = design({'example':'suggestions','overrides':choices})
        self.assertEqual(ready['issues'],[])
        self.assertNotIn('suggestion',json.dumps(ready['registry']))

    def test_unknown_qualifiers_leave_manual_choice(self):
        result = analyze({'worker':'ManagerEmployeeId'})
        self.assertIsNone(result['registry'])
        self.assertNotIn('suggestion',by_key(result,'source','worker'))

    def test_second_pair_and_incompatible_wire_types(self):
        result = analyze({'badge':'AssociateNumber','minutes':'EmployeeIdentifier'},
                         {'payCode':'PayTypeCode','accepted':'StaffKey'},
                         source='shifts',target='ledger')
        self.assertIsNone(result['registry'])
        self.assertEqual(by_key(result,'source','badge')['suggestion']['name'],'AssociateNumber')
        self.assertEqual(by_key(result,'target','payCode')['suggestion']['name'],'PayTypeCode')
        self.assertNotIn('suggestion',by_key(result,'source','minutes'))
        self.assertNotIn('suggestion',by_key(result,'target','accepted'))
        with self.assertRaises(Invalid):
            analyze({'minutes':'EmployeeIdentifier'},source='shifts',
                    overrides={'source':{'badge':'EmployeeIdentifier'}})

    def test_no_advice_on_payroll_decisions_or_hours(self):
        result = analyze({'approved':'EmployeeKey','signed_off':'WorkedDay','hours':'PayTypeCode',
                          'period':'TimeRecordKey'},{'status':'StaffNumber','hours':'ShiftKey'})
        self.assertIsNone(result['registry'])
        self.assertEqual(len(result['issues']),6)
        self.assertNotIn('suggestion',json.dumps(result))

    def test_multiple_plausible_fields_require_manual_review(self):
        ambiguous = analyze({'worker':'StaffKey','entry':'EmployeeIdentifier'})
        self.assertIsNone(ambiguous['registry'])
        self.assertNotIn('suggestion',by_key(ambiguous,'source','worker'))
        collision = analyze({'worker':'Badge','entry':'WorkerID'})
        self.assertIsNone(collision['registry'])
        self.assertNotIn('suggestion',by_key(collision,'source','worker'))

    def test_never_take_an_existing_binding(self):
        result = analyze({'worker':'StaffKey','entry':'ExternalRef9'},
                         overrides={'source':{'entry':'StaffKey'}})
        self.assertIsNone(result['registry'])
        self.assertNotIn('suggestion',by_key(result,'source','worker'))


if __name__ == '__main__':
    print(json.dumps(evaluate(),sort_keys=True))
    unittest.main()
