from generate_education import ALPHABET, RANDOM_LESSONS, validate_catalog

def run():
    assert validate_catalog()
    assert len(ALPHABET) == 26
    assert len(RANDOM_LESSONS) >= 22
    assert len({x[0] for x in RANDOM_LESSONS}) == len(RANDOM_LESSONS)
    print("PASS: A-Z sequence, unique lesson IDs, required lesson fields")

if __name__ == "__main__":
    run()
