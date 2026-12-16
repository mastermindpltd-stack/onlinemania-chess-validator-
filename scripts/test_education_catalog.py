from scripts.generate_education import ALPHABET, RANDOM_LESSONS, validate_catalog

def test_catalog():
    assert validate_catalog()
    assert len(ALPHABET) == 26
    assert len(RANDOM_LESSONS) >= 10
    assert len({x[0] for x in RANDOM_LESSONS}) == len(RANDOM_LESSONS)
