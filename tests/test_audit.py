import datetime
import doctest
import importlib
import json
import random
import re
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from kr_rrn_validation_claim_audit.audit import audit, claims, evidence, prose
from kr_rrn_validation_claim_audit.phrases import (
    GENERIC_NAMES,
    NORRNVALIDATION,
    README_PROSE_BAN,
    RRNVALIDATION,
)

VALID = '9710139019902'
WRONG_CHECK = '9710139019903'
ALL_ZERO = '0000000000000'
SHORT = '971013901990'
Y2K = '0002293019902'
FOREIGNER = '9710135019901'
FULLWIDTH = '\uff19\uff17\uff11\uff10\uff11\uff13-\uff19\uff10\uff11\uff19\uff19\uff10\uff12'
ARABIC = '\u0669\u0667\u0661\u0660\u0661\u0663\u0669\u0660\u0661\u0669\u0669\u0660\u0662'

# The 20 phrase hazards and 9 term hazards in the README.
PHRASE_HAZARDS = (
    'validate rrn', 'rrn validation', 'rrn validator', 'rrn check',
    'check rrn', 'verify rrn', 'rrn verification', 'validate rrn number',
    'rrn number validation', 'valid rrn', 'rrn is valid', 'rrn is invalid',
    'rrn validity', 'rrn format validation', 'validate rrn format',
    'rrn validation check', 'check rrn number', 'rrn number check',
    'verify rrn number', 'rrn number verification',
)
TERM_HAZARDS = (
    'rrn', 'rrn number', 'korean resident registration number',
    '\uc8fc\ubbfc\ub4f1\ub85d\ubc88\ud638', 'check digit', 'mod 11', 'sex digit',
    'place of birth', 'alien registration number',
)


def seeded_rrns(count, seed=347):
    # Draw order year, month, day, seventh digit, place, rest: this is
    # the order that reproduces the spec counts (57/55/51). The spec
    # text lists the fields as day, month, year, which does not
    # reproduce them; the numbers below are asserted as generated here.
    from stdnum.kr import rrn

    rng = random.Random(seed)
    numbers = []
    for _ in range(count):
        year = rng.randint(0, 99)
        month = rng.randint(1, 12)
        day = rng.randint(1, 28)
        sex = rng.randint(1, 8)
        place = rng.randint(0, 96)
        rest = rng.randint(0, 999)
        base = '%02d%02d%02d%d%02d%03d' % (year, month, day, sex, place, rest)
        numbers.append(base + rrn.calc_check_digit(base))
    return numbers


class AuditTests(unittest.TestCase):
    def test_lists(self):
        self.assertEqual(len(RRNVALIDATION), 50)
        self.assertEqual(len(NORRNVALIDATION), 24)
        self.assertEqual(len(GENERIC_NAMES), 24)
        self.assertEqual(len(set(RRNVALIDATION)), 50)
        self.assertEqual(len(set(NORRNVALIDATION)), 24)
        self.assertEqual(len(set(GENERIC_NAMES)), 24)
        self.assertFalse(set(RRNVALIDATION) & set(NORRNVALIDATION))
        self.assertFalse(set(RRNVALIDATION) & set(GENERIC_NAMES))
        self.assertFalse(set(NORRNVALIDATION) & set(GENERIC_NAMES))
        for item in NORRNVALIDATION:
            with self.subTest(item=item):
                self.assertTrue(any(yes in item for yes in RRNVALIDATION))
        self.assertEqual(len(README_PROSE_BAN), 74)
        self.assertEqual(set(README_PROSE_BAN),
                         set(RRNVALIDATION) | set(NORRNVALIDATION))
        for name in GENERIC_NAMES:
            with self.subTest(name=name):
                self.assertIn(name.replace('_', ' '), RRNVALIDATION)

    def test_claims(self):
        for item in RRNVALIDATION:
            with self.subTest(item=item):
                self.assertEqual(claims(item), (True, False))
        for item in NORRNVALIDATION:
            with self.subTest(item=item):
                self.assertEqual(claims(item), (False, True))
        # NORRNVALIDATION span removal: the NO span never also counts YES.
        self.assertEqual(claims('does not validate rrn'), (False, True))
        self.assertEqual(claims('does not validate rrn number format'),
                         (False, True))
        self.assertEqual(claims('no rrn validation'), (False, True))
        self.assertEqual(claims('the tool does not validate rrn at all'),
                         (False, True))
        # Fenced code excluded, inline code counts.
        self.assertEqual(claims(prose('```\nvalidate rrn\n```')),
                         (False, False))
        self.assertEqual(claims(prose('~~~\nvalidate rrn\n~~~')),
                         (False, False))
        self.assertEqual(claims('`validate rrn`'), (True, False))
        self.assertEqual(claims('it can `check rrn` numbers'), (True, False))
        # Word boundaries: plurals and longer words are not the wording.
        self.assertEqual(claims('validate rrns'), (False, False))
        self.assertEqual(claims('valid rrns pass'), (False, False))
        self.assertEqual(claims('Verhoeff passes 57 of 500 valid RRNs'),
                         (False, False))
        self.assertEqual(claims('Damm passes 55 of 500 and Luhn passes '
                                '51 of 500 valid RRNs'), (False, False))
        # Longest first: the longest wording wins, still one YES claim.
        self.assertEqual(claims('validate rrn number format'), (True, False))
        self.assertEqual(claims('does not validate rrn number'),
                         (False, True))
        # Contractions and hyphens normalise before matching.
        self.assertEqual(claims("it doesn't validate rrn"), (False, True))
        self.assertEqual(claims('rrn-validation'), (True, False))

    def test_routes_and_live_stdnum(self):
        for source in (
            'from stdnum.kr.rrn import validate\nvalidate(x)',
            'from stdnum.kr.rrn import is_valid\nis_valid(x)',
            'from stdnum.kr.rrn import validate as v\nv(x)',
            'from stdnum.kr.rrn import is_valid as ok\nok(x)',
            'from stdnum.kr import rrn\nrrn.validate(x)',
            'from stdnum.kr import rrn\nrrn.is_valid(x)',
            'from stdnum.kr import rrn as r\nr.validate(x)',
            'import stdnum.kr.rrn\nstdnum.kr.rrn.validate(x)',
            'import stdnum.kr.rrn\nstdnum.kr.rrn.is_valid(x)',
            'import stdnum.kr.rrn as x\nx.validate(x)',
            'import stdnum\nstdnum.kr.rrn.validate(x)',
            'import stdnum\nstdnum.kr.rrn.is_valid(x)',
        ):
            with self.subTest(source=source):
                self.assertTrue(evidence(source))
        for source in (
            'validate(x)',
            'is_valid(x)',
            'x.validate(x)',
            'x.is_valid(x)',
            'import stdnum.kr\nstdnum.kr.rrn.validate(x)',
            'import stdnum.kr\nstdnum.kr.rrn.is_valid(x)',
            'from stdnum.kr import vat\nvat.validate(x)',
            'from stdnum.kr import vat\nvat.is_valid(x)',
            'from stdnum.kr import brn\nbrn.validate(x)',
            'from stdnum.kr import brn\nbrn.is_valid(x)',
            'import stdnum.kr.brn\nstdnum.kr.brn.validate(x)',
            'from stdnum.kr.rrn import compact\ncompact(x)',
            'from stdnum.kr.rrn import format\nformat(x)',
            'from stdnum.kr.rrn import calc_check_digit\ncalc_check_digit(x)',
            'from stdnum.kr.rrn import get_birth_date\nget_birth_date(x)',
            'from stdnum.kr import rrn\nrrn.compact(x)',
            'from stdnum.kr import rrn\nrrn.format(x)',
            'from stdnum.kr import rrn\nrrn.calc_check_digit(x)',
            'from stdnum.kr import rrn\nrrn.get_birth_date(x)',
            'from stdnum.kr.rrn import validate\nvalidate = None\nvalidate(x)',
            'from stdnum.kr.rrn import validate\ndef validate(x):\n    pass\nvalidate(x)',
            'from stdnum.kr.rrn import validate\nclass validate:\n    pass\nvalidate(x)',
            'from stdnum.kr.rrn import validate\n'
            'with open("f") as validate:\n    validate(x)',
            'from stdnum.kr import rrn\nrrn = None\nrrn.validate(x)',
            'from stdnum.kr.rrn import validate\nvalidate(x)\nvalidate = 1',
            'import stdnum.kr.rrn\nstdnum.kr.rrn.validate(x)\n'
            'def validate(x):\n    pass',
        ):
            with self.subTest(source=source):
                self.assertFalse(evidence(source))
        try:
            from stdnum.kr import brn, rrn
            from stdnum.exceptions import (
                InvalidChecksum,
                InvalidComponent,
                InvalidFormat,
                InvalidLength,
            )
        except ImportError:
            return
        # Docstring example, live.
        self.assertEqual(rrn.validate('971013-9019902'), VALID)
        self.assertTrue(rrn.is_valid('971013-9019902'))
        with self.assertRaises(InvalidChecksum):
            rrn.validate('971013-9019903')
        self.assertFalse(rrn.is_valid('971013-9019903'))
        # Sex/century digit mapping, one valid number per seventh digit.
        sex_cases = (
            ('9710130019908', datetime.date(1897, 10, 13)),
            ('9710131019901', datetime.date(1997, 10, 13)),
            ('9710132019903', datetime.date(1997, 10, 13)),
            ('9710133019906', datetime.date(2097, 10, 13)),
            ('9710134019909', datetime.date(2097, 10, 13)),
            ('9710135019901', datetime.date(1997, 10, 13)),
            ('9710136019904', datetime.date(1997, 10, 13)),
            ('9710137019907', datetime.date(2097, 10, 13)),
            ('9710138019900', datetime.date(2097, 10, 13)),
            ('9710139019902', datetime.date(1897, 10, 13)),
        )
        for value, birth in sex_cases:
            with self.subTest(value=value):
                self.assertTrue(rrn.is_valid(value))
                self.assertEqual(rrn.validate(value), value)
                self.assertEqual(rrn.get_birth_date(value), birth)
        for value in (
            VALID, '971013-9019902', '9710130019908', '9710131019901',
            '9710132019903', '9710133019906', '9710134019909',
            '9710135019901', '9710136019904', '9710137019907',
            '9710138019900', Y2K, '9710131969908', '9710131009902',
            '97-1013-9019902', '9710139019902-', '971013--9019902',
            '9710139019902 ', ' 9710139019902', '9710139019902\t',
            '9710139019902\n', '9710139019902\u00a0', '\u00a09710139019902',
            '971013\u20139019902', '971013\u20149019902', '971013\u22129019902',
            '971013\uff0d9019902', FULLWIDTH,
        ):
            with self.subTest(value=value):
                self.assertTrue(rrn.is_valid(value))
        self.assertTrue(rrn.is_valid(VALID, allow_future=False))
        self.assertTrue(rrn.is_valid('9710133019906'))
        self.assertFalse(rrn.is_valid('9710133019906', allow_future=False))
        for value in (
            WRONG_CHECK, '9913319019902', '9902291019902', '0002299019909',
            '0002290019904', '0000001019904', '9713001019901',
            '9713321019902', ALL_ZERO, '9710131979906', '9710131979900',
            '971013901990', '97101390199022', '97-1013',
            '9710139019902X', '97101390199X2', '97101X9019902',
            '971013 9019902', '971013\u00a09019902', '971013\t9019902',
            '971013\n9019902', '9710139019902\u200b', '9710139019902\x00',
            '9710139019902_', '9710139019902+', '', '123',
            'KR9710139019902', ARABIC, '0002291019907',
        ):
            with self.subTest(value=value):
                self.assertFalse(rrn.is_valid(value))
        for value in (None, 9710139019902, 9710139019902.0, b'9710139019902',
                      0, 1.5, True, {'a': 1}, ['13585627'], [1, 2, 3]):
            with self.subTest(value=value):
                self.assertFalse(rrn.is_valid(value))
        for value in (['9710139019902'], ('9710139019902',),
                      {'9710139019902'}, {'9710139019902': 1}):
            with self.subTest(value=value):
                self.assertTrue(rrn.is_valid(value))
        for value, expected in (
            (VALID, VALID), ('971013-9019902', VALID),
            ('97-1013-9019902', VALID), ('9710139019902-', VALID),
            ('9710130019908', '9710130019908'),
            ('9710131019901', '9710131019901'),
            ('9710132019903', '9710132019903'),
            ('9710133019906', '9710133019906'),
            ('9710134019909', '9710134019909'),
            ('9710135019901', '9710135019901'),
            ('9710136019904', '9710136019904'),
            ('9710137019907', '9710137019907'),
            ('9710138019900', '9710138019900'), (Y2K, Y2K),
            ('9710131969908', '9710131969908'),
            ('9710131009902', '9710131009902'),
        ):
            with self.subTest(value=value):
                self.assertEqual(rrn.validate(value), expected)
        self.assertEqual(rrn.validate(VALID, allow_future=False), VALID)
        for value in ('9710139019902 ', ' 9710139019902',
                      ' 9710139019902 ', '9710139019902\t',
                      '9710139019902\n', '9710139019902\u00a0',
                      '971013\u20139019902', FULLWIDTH):
            with self.subTest(value=value):
                self.assertEqual(rrn.validate(value), VALID)
        with self.assertRaises(InvalidChecksum):
            rrn.validate(WRONG_CHECK)
        with self.assertRaises(InvalidComponent):
            rrn.validate('9710133019906', allow_future=False)
        for value in (
            '9913319019902', '9902291019902', '0002299019909',
            '0002290019904', '0000001019904', '9713001019901',
            '9713321019902', ALL_ZERO, '9710131979906', '9710131979900',
        ):
            with self.subTest(value=value):
                with self.assertRaises(InvalidComponent):
                    rrn.validate(value)
        for value in ('971013901990', '97101390199022', '97-1013'):
            with self.subTest(value=value):
                with self.assertRaises(InvalidLength):
                    rrn.validate(value)
        for value in (
            '', 'abc', '9710139019902X', '97101390199X2', '97101X9019902',
            '971013 9019902', '971013\u00a09019902', '971013\t9019902',
            '971013\n9019902', '9710139019902\u200b', '9710139019902\x00',
            '9710139019902_', '9710139019902+', 'KR9710139019902', ARABIC,
        ):
            with self.subTest(value=value):
                with self.assertRaises(InvalidFormat):
                    rrn.validate(value)
        with self.assertRaises(InvalidFormat):
            rrn.validate(ARABIC)
        for value in (['9710139019902'], ('9710139019902',),
                      {'9710139019902'}, {'9710139019902': 1}):
            with self.subTest(value=value):
                self.assertEqual(rrn.validate(value), VALID)
        self.assertEqual(rrn.validate(
            ['9', '7', '1', '0', '1', '3', '-', '9', '0', '1', '9', '9',
             '0', '2']), VALID)
        with self.assertRaises(InvalidFormat):
            rrn.validate({'a': 1})
        with self.assertRaises(InvalidFormat):
            rrn.validate({'9710139019902': 1, 'x': 2})
        # Live: a single-element list of an 8-digit string compacts to
        # 8 digits, so it fails on the LENGTH leg, not the format leg.
        # The spec text says InvalidFormat here; live it is InvalidLength.
        with self.assertRaises(InvalidLength):
            rrn.validate(['13585627'])
        with self.assertRaises(InvalidFormat):
            rrn.validate([1, 2, 3])
        for value in (None, 9710139019902, 9710139019902.0, 0, 1.5, True,
                      b'9710139019902'):
            with self.subTest(value=value):
                with self.assertRaises(InvalidFormat):
                    rrn.validate(value)
        for value, expected in (
            ('971013-9019902', VALID), ('97-1013-9019902', VALID),
            ('9710139019902-', VALID), ('971013--9019902', VALID),
            (VALID, VALID), (' 971013-9019902 ', VALID),
            ('\t971013-9019902\n', VALID), ('9710139019903', WRONG_CHECK),
            ('971013 9019902', '971013 9019902'),
            ('971013\u00a09019902', '971013 9019902'),
            ('KR9710139019902', 'KR9710139019902'), ('', ''),
            (FULLWIDTH, VALID), ('971013\u20139019902', VALID),
        ):
            with self.subTest(value=value):
                self.assertEqual(rrn.compact(value), expected)
        with self.assertRaises(InvalidFormat):
            rrn.compact(None)
        for value, expected in (
            (VALID, '971013-9019902'), ('971013-9019902', '971013-9019902'),
            (WRONG_CHECK, '971013-9019903'), ('', ''), ('123', '123'),
            ('971013901990', '971013901990'),
            ('97101390199022', '97101390199022'),
            (' 971013-9019902 ', '971013-9019902'),
            (FULLWIDTH, '971013-9019902'),
        ):
            with self.subTest(value=value):
                self.assertEqual(rrn.format(value), expected)
        self.assertIsNot(rrn.format, rrn.compact)
        with self.assertRaises(InvalidFormat):
            rrn.format(None)
        for base, digit in (
            ('971013901990', '2'), ('971013101990', '1'),
            ('000229301990', '2'), ('971013501990', '1'),
            ('800101123456', '0'), ('971013100002', '1'),
            ('971013100000', '0'), ('971013100004', '1'), ('', '1'),
            ('123', '2'),
        ):
            with self.subTest(base=base):
                self.assertEqual(rrn.calc_check_digit(base), digit)
        with self.assertRaises(ValueError):
            rrn.calc_check_digit('abc')
        with self.assertRaises(TypeError):
            rrn.calc_check_digit(None)
        for value, birth in (
            (VALID, datetime.date(1897, 10, 13)),
            (Y2K, datetime.date(2000, 2, 29)),
            ('971013-9019902', datetime.date(1897, 10, 13)),
            (FOREIGNER, datetime.date(1997, 10, 13)),
            ('9710137019907', datetime.date(2097, 10, 13)),
            ('971013901990', datetime.date(1897, 10, 13)),
        ):
            with self.subTest(value=value):
                self.assertEqual(rrn.get_birth_date(value), birth)
        with self.assertRaises(InvalidComponent):
            rrn.get_birth_date('9913319019902')
        with self.assertRaises(InvalidComponent):
            rrn.get_birth_date('9710133019906', allow_future=False)
        with self.assertRaises(ValueError):
            rrn.get_birth_date('123')
        with self.assertRaises(ValueError):
            rrn.get_birth_date('97101X9019902')
        with self.assertRaises(InvalidFormat):
            rrn.get_birth_date(None)
        self.assertTrue(hasattr(rrn, 'calc_check_digit'))
        self.assertTrue(hasattr(rrn, 'get_birth_date'))
        for name in ('calc_check_digits', 'checksum', 'mask', 'get_gender',
                     'split', 'to_isin', 'from_isin', 'get_check_digit'):
            with self.subTest(name=name):
                self.assertFalse(hasattr(rrn, name))
        # brn is the module vat aliases; a vat/brn call is never RRN.
        self.assertEqual(brn.validate('116-82-00276'), '1168200276')
        self.assertEqual(brn.validate('1168200276'), '1168200276')
        self.assertEqual(brn.validate('1168200277'), '1168200277')
        self.assertEqual(brn.validate('1234567890'), '1234567890')
        with self.assertRaises(InvalidLength):
            brn.validate(VALID)
        with self.assertRaises(InvalidLength):
            brn.validate('123456789')
        with self.assertRaises(InvalidLength):
            brn.validate('12345678a')
        with self.assertRaises(InvalidFormat):
            brn.validate('123456789a')
        with self.assertRaises(InvalidComponent):
            brn.validate('1010000000')
        self.assertEqual(brn.format('1348672683'), '134-86-72683')
        # Seeded run: 500/500 valid, all 10 check digits, bare-algorithm
        # pass counts, and the 20,000-base check-digit spread.
        from stdnum import damm, luhn, verhoeff

        numbers = seeded_rrns(500)
        self.assertEqual(len(numbers), 500)
        self.assertTrue(all(rrn.is_valid(value) for value in numbers))
        self.assertEqual(len(set(value[-1] for value in numbers)), 10)
        self.assertEqual(
            sum(1 for value in numbers if verhoeff.is_valid(value)), 57)
        self.assertEqual(
            sum(1 for value in numbers if damm.is_valid(value)), 55)
        self.assertEqual(
            sum(1 for value in numbers if luhn.is_valid(value)), 51)
        self.assertFalse(verhoeff.is_valid(VALID))
        self.assertFalse(damm.is_valid(VALID))
        self.assertFalse(luhn.is_valid(VALID))
        spread = Counter(value[-1] for value in seeded_rrns(20000))
        self.assertEqual(spread['1'], 3681)
        for digit in '023456789':
            with self.subTest(digit=digit):
                self.assertTrue(1757 <= spread[digit] <= 1885)
        self.assertEqual(doctest.testmod(rrn, optionflags=doctest.IGNORE_EXCEPTION_DETAIL).failed, 0)
        self.assertEqual(doctest.testmod(brn, optionflags=doctest.IGNORE_EXCEPTION_DETAIL).failed, 0)
        # No personalid module; import stdnum.kr binds brn and vat only.
        with self.assertRaises(ImportError):
            from stdnum.kr import personalid  # noqa: F401
        with self.assertRaises(ModuleNotFoundError):
            importlib.import_module('stdnum.kr.personalid')
        with self.assertRaises(ModuleNotFoundError):
            importlib.import_module('stdnum.kr.vat')
        from stdnum.kr import vat

        self.assertEqual(vat.__name__, 'stdnum.kr.brn')
        result = subprocess.run(
            [sys.executable, '-c',
             'import stdnum.kr; print(hasattr(stdnum.kr, "rrn"), '
             'hasattr(stdnum.kr, "brn"), hasattr(stdnum.kr, "vat"))'],
            text=True, capture_output=True)
        self.assertEqual(result.stdout.strip(), 'False True True')

    def test_generic_and_live_validators(self):
        for name in GENERIC_NAMES:
            with self.subTest(name=name):
                self.assertTrue(evidence('obj.' + name + '(x)'))
                self.assertTrue(evidence('from foo import ' + name + '\n'
                                         + name + '(x)'))
        for source in ('validate_rrn(x)', 'is_valid_rrn(x)',
                       'from stdnum.kr.rrn import validate\n'
                       'validate_rrn(x)'):
            with self.subTest(source=source):
                self.assertFalse(evidence(source))
        try:
            import validators
        except ImportError:
            return
        for name in ('rrn', 'kr_rrn', 'korean_rrn',
                     'korean_resident_registration_number',
                     'resident_registration_number', 'korean_resident',
                     'jumin', 'juminbunho', 'rrn_kr', 'kr_resident',
                     'south_korean_rrn', 'korean_rrn_number'):
            with self.subTest(name=name):
                self.assertFalse(hasattr(validators, name))
        self.assertFalse([attr for attr in dir(validators)
                          if 'rrn' in attr or 'korea' in attr
                          or 'jumin' in attr])

    def test_not_evidence_and_live_idutils(self):
        for source in (
            'validate(x)', 'is_valid(x)', 'x.is_valid(x)',
            'import re\nre.match(x, y)', 'import re\nre.search(x, y)',
            'import re\nre.fullmatch(x, y)',
            'from stdnum.kr.rrn import validate\nvalidate = None\nvalidate(x)',
            'from stdnum.kr.rrn import validate\n'
            'with open("f") as validate:\n    validate(x)',
            'from stdnum.fi import hetu\nhetu.validate(x)',
            'from stdnum.fi import hetu\nhetu.is_valid(x)',
            'from stdnum.de import idnr\nidnr.validate(x)',
            'from stdnum.hr import oib\noib.validate(x)',
            'from stdnum.no import fodselsnummer\n'
            'fodselsnummer.validate(x)',
            'from stdnum.no.fodselsnummer import get_gender\n'
            'get_gender(x)',
            'from stdnum.dk import cvr\ncvr.validate(x)',
            'from stdnum.no import mva\nmva.validate(x)',
            'from stdnum.no import kontonr\nkontonr.validate(x)',
            'from stdnum.no import orgnr\norgnr.validate(x)',
            'from stdnum import isin\nisin.validate(x)',
            'import validators\nvalidators.isin(x)',
            'from stdnum.pl import pesel\npesel.validate(x)',
            'from stdnum import verhoeff\nverhoeff.is_valid(x)',
            'from stdnum import damm\ndamm.is_valid(x)',
            'from stdnum import luhn\nluhn.is_valid(x)',
            'from stdnum import gs1_128\ngs1_128.validate(x)',
            'from stdnum import ean\nean.validate(x)',
            'from idutils import is_pmid\nis_pmid(x)',
            'from idutils import is_ean\nis_ean(x)',
            'import subprocess\nsubprocess.run(["rrn-check", x])',
            '# validate rrn\nx = 1',
            '"from stdnum.kr.rrn import validate"',
            'from stdnum.kr.rrn import validate\n'
            'import other\n'
            'other.validate(x)',
        ):
            with self.subTest(source=source):
                self.assertFalse(evidence(source))
        self.assertFalse(evidence('def broken(:\n  pass'))
        # Split-module evidence does not count: the import lives in one
        # file and the bare call in another, so neither file evidences.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'a.py').write_text(
                'from stdnum.kr.rrn import validate\n')
            (root / 'b.py').write_text('validate(x)\n')
            self.assertFalse(audit(root)['production_evidence'])
            (root / 'b.py').write_text(
                'from stdnum.kr.rrn import validate\nvalidate(x)\n')
            self.assertTrue(audit(root)['production_evidence'])
        try:
            import idutils
        except ImportError:
            return
        probes = (VALID, WRONG_CHECK, ALL_ZERO, SHORT)
        expected = (
            ('is_pmid',), ('is_ean', 'is_ean13', 'is_pmid'),
            ('is_ean', 'is_ean13', 'is_pmid'), ('is_pmid',),
        )
        predicates = [attr for attr in dir(idutils)
                      if attr.startswith('is_')]
        self.assertEqual(len(predicates), 48)
        for probe, hits in zip(probes, expected):
            with self.subTest(probe=probe):
                found = [attr for attr in predicates
                         if getattr(idutils, attr)(probe)]
                self.assertEqual(sorted(found), sorted(hits))
                self.assertTrue(bool(idutils.is_pmid(probe)))
                self.assertFalse(bool(idutils.is_gnd(probe)))
        self.assertEqual(
            [idutils.detect_identifier_schemes(probe) for probe in probes],
            [['pmid'], ['ean13'], ['ean13'], ['pmid']])
        for probe in probes:
            with self.subTest(probe=probe):
                self.assertEqual(idutils.normalize_pid(probe, 'rrn'), probe)
                self.assertEqual(idutils.to_url(probe, 'rrn'), '')
        self.assertFalse(hasattr(idutils, 'is_rrn'))
        self.assertFalse(hasattr(idutils, 'is_kr_rrn'))
        try:
            from stdnum.fi import hetu
            from stdnum.de import idnr
            from stdnum.hr import oib
            from stdnum import damm, gs1_128
        except ImportError:
            return
        for module in (hetu, idnr, oib):
            with self.subTest(module=module.__name__):
                self.assertFalse(module.is_valid(VALID))
                self.assertFalse(module.is_valid(SHORT))
        # Sibling sweep, targeted live assertions.
        sibling_cases = (
            ('gs1_128', 'valid', True), ('gs1_128', 'wrong', True),
            ('gs1_128', 'zero', True), ('gs1_128', 'short', True),
            ('gs1_128', 'y2k', True), ('gs1_128', 'foreigner', True),
            ('ean', 'wrong', True), ('ean', 'valid', False),
            ('mk.edb', 'wrong', True),
            ('co.nit', 'zero', True), ('damm', 'zero', True),
            ('ean', 'zero', True), ('fr.nif', 'zero', True),
            ('luhn', 'zero', True), ('md.idno', 'zero', True),
            ('pt.cc', 'zero', True),
            ('fi.veronumero', 'short', True),
            ('iso7064.mod_11_10', 'short', True),
            ('li.peid', 'short', True), ('my.nric', 'short', True),
            ('ch.esr', 'y2k', True), ('li.peid', 'y2k', True),
            ('damm', 'foreigner', True),
        )
        probe_values = {'valid': VALID, 'wrong': WRONG_CHECK,
                        'zero': ALL_ZERO, 'short': SHORT, 'y2k': Y2K,
                        'foreigner': FOREIGNER}
        for module_name, probe_name, expected_value in sibling_cases:
            with self.subTest(module=module_name, probe=probe_name):
                module = importlib.import_module('stdnum.' + module_name)
                self.assertEqual(
                    bool(module.is_valid(probe_values[probe_name])),
                    expected_value)
        self.assertTrue(damm.is_valid(FOREIGNER))

    def test_cli(self):
        root = Path(__file__).resolve().parents[1]
        readme = (root / 'README.md').read_text(encoding='utf-8')
        # README prose self-audit, with the word-boundary matcher the
        # tool itself uses -- never raw substring counts, so the
        # plural "valid RRNs" in the Verhoeff/Damm/Luhn sentences is
        # not the wording "valid rrn".
        self.assertEqual(claims(prose(readme)), (False, False))
        prose_text = prose(readme)
        self.assertNotIn('kr-rrn-validation-claim-audit', prose_text)
        self.assertNotIn('documented-rrn-validation-claim-false', prose_text)
        self.assertNotIn('documented-no-rrn-validation-claim-false',
                         prose_text)
        self.assertNotIn('the phrase', readme)
        self.assertNotIn('a tool that', readme)
        for phrase in PHRASE_HAZARDS:
            with self.subTest(phrase=phrase):
                self.assertIn('```\n' + phrase + '\n```', readme)
        self.assertEqual(
            readme.count('The bare wording above is deliberately an '
                         'RRNVALIDATION wording'), 20)
        for term in TERM_HAZARDS:
            with self.subTest(term=term):
                self.assertIn('```\n' + term + '\n```', readme)
        self.assertEqual(
            readme.count('The wording above is deliberately NOT in the '
                         'wording lists'), 9)
        # The four ban-forced rewordings, and the verbatim plural lines.
        self.assertIn('"check the number before filing"', readme)
        self.assertNotIn('"validate rrn before filing"', prose_text)
        self.assertIn('A well-formed RRN says nothing about the person '
                      'beyond the birth date and the sex/century digit '
                      'the number itself encodes', readme)
        self.assertIn("compact does NOT strip inner spaces \u2014 a doc "
                      "showing '971013 9019902' as a well-formed RRN is "
                      'wrong.', readme)
        self.assertIn('The tool never claims it judges RRN numbers '
                      'itself', readme)
        self.assertIn('Verhoeff passes 57 of 500 valid RRNs \u2014 a '
                      'Verhoeff pass is never RRN evidence.', readme)
        self.assertIn('Damm passes 55 of 500 and Luhn passes 51 of 500 '
                      'valid RRNs \u2014 a bare algorithm pass is never '
                      'RRN evidence.', readme)
        self.assertIn('```\ndoes not validate rrn\n```', readme)
        # CLI: --version, exit codes, --json, --ignore, finding IDs.
        result = subprocess.run(
            [sys.executable, '-m', 'kr_rrn_validation_claim_audit',
             '--version'], text=True, capture_output=True, cwd=str(root))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), '0.1.0')
        result = subprocess.run(
            [sys.executable, '-m', 'kr_rrn_validation_claim_audit',
             'audit', '/nonexistent-path-rrn-audit'],
            text=True, capture_output=True, cwd=str(root))
        self.assertEqual(result.returncode, 1)
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            cmd = [sys.executable, '-m', 'kr_rrn_validation_claim_audit',
                   'audit', directory, '--json']
            (repo / 'README.md').write_text('validate rrn')
            result = subprocess.run(cmd, text=True, capture_output=True,
                                    cwd=str(root))
            self.assertEqual(result.returncode, 2)
            findings = json.loads(result.stdout)['findings']
            self.assertEqual(len(findings), 1)
            self.assertEqual(findings[0]['id'],
                             'documented-rrn-validation-claim-false')
            self.assertEqual(findings[0]['severity'], 'HIGH')
            (repo / 'README.md').write_text('does not validate rrn')
            (repo / 'code.py').write_text(
                'from stdnum.kr import rrn\nrrn.validate(x)')
            result = subprocess.run(cmd, text=True, capture_output=True,
                                    cwd=str(root))
            self.assertEqual(result.returncode, 2)
            findings = json.loads(result.stdout)['findings']
            self.assertEqual(len(findings), 1)
            self.assertEqual(findings[0]['id'],
                             'documented-no-rrn-validation-claim-false')
            self.assertEqual(findings[0]['severity'], 'HIGH')
            result = subprocess.run(cmd + ['--ignore', 'code.py'],
                                    text=True, capture_output=True, cwd=str(root))
            self.assertEqual(result.returncode, 0)
            self.assertEqual(json.loads(result.stdout)['findings'], [])
            # --ignore with a directory prefix: the only finding sits
            # under the ignored path, so the audit passes.
            (repo / 'code.py').unlink()
            (repo / 'src').mkdir()
            (repo / 'src' / 'code.py').write_text(
                'from stdnum.kr import rrn\nrrn.validate(x)')
            result = subprocess.run(cmd, text=True, capture_output=True,
                                    cwd=str(root))
            self.assertEqual(result.returncode, 2)
            result = subprocess.run(cmd + ['--ignore', 'src'],
                                    text=True, capture_output=True, cwd=str(root))
            self.assertEqual(result.returncode, 0)
            # Test-only evidence gives the MEDIUM variant.
            (repo / 'src').rename(repo / 'tests')
            (repo / 'tests' / 'code.py').rename(
                repo / 'tests' / 'test_code.py')
            result = subprocess.run(cmd, text=True, capture_output=True,
                                    cwd=str(root))
            self.assertEqual(result.returncode, 0)
            (repo / 'README.md').write_text('validate rrn')
            result = subprocess.run(cmd, text=True, capture_output=True,
                                    cwd=str(root))
            findings = json.loads(result.stdout)['findings']
            self.assertEqual(len(findings), 1)
            self.assertEqual(findings[0]['id'],
                             'documented-rrn-validation-claim-false')
            self.assertEqual(findings[0]['severity'], 'MEDIUM')
            result = subprocess.run(cmd + ['--fail-on', 'medium'],
                                    text=True, capture_output=True, cwd=str(root))
            self.assertEqual(result.returncode, 2)
        self.assertFalse(audit(root)['findings'])


if __name__ == '__main__':
    unittest.main()
