import pytest

from backend.database import _get_effective_reference_status
from backend.export import _effective_status
from backend.refchecker_wrapper import (
    ProgressRefChecker,
    _llm_found_metadata_matches_citation,
)
from refchecker.llm.hallucination_verifier import LLMHallucinationVerifier


@pytest.mark.parametrize(
    'title,found_title,verified',
    [
        ('AIによる架空都市の降雪量予測', 'AIロボットと医療倫理', False),
        ('ＡＩロボットと医療倫理', 'AIロボットと医療倫理', True),
        ('', '', False),
    ],
)
def test_history_export_and_stats_compare_full_title(title, found_title, verified):
    ref = {
        'status': 'hallucination',
        'title': title,
        'year': 2019,
        'authors': ['T. Author'],
        'errors': [{'error_type': 'unverified'}],
        'hallucination_assessment': {
            'verdict': 'LIKELY',
            'link': 'https://doi.org/10.7248/jjrhi.58.343',
            'found_title': found_title,
            'found_year': '2019',
            'found_authors': 'T. Author',
        },
    }

    assert _get_effective_reference_status(ref, True) == (
        'verified' if verified else 'hallucination'
    )
    assert _effective_status(ref) == ('verified' if verified else 'hallucinated')
    assert _llm_found_metadata_matches_citation(ref) is verified
    stats = ProgressRefChecker._compute_ref_stats(ref)
    assert stats['verified_count'] == (1 if verified else 0)
    assert stats['hallucination_count'] == (0 if verified else 1)


def test_hallucination_prefix_check_preserves_non_latin_letters():
    assert not LLMHallucinationVerifier._titles_are_compatible_prefixes(
        'AI GPTによる架空都市の降雪量予測',
        'AI GPTによる医療倫理の考察',
    )
    assert LLMHallucinationVerifier._titles_are_compatible_prefixes(
        'Fairness and Machine Learning',
        'Fairness and Machine Learning: Limitations and Opportunities',
    )


def test_distinct_japanese_titles_have_distinct_seen_reference_keys():
    from backend.database import Database

    first = Database.reference_identity_key(
        {'title': 'AIによる架空都市の降雪量予測', 'year': 2019}
    )
    second = Database.reference_identity_key(
        {'title': 'ＡＩロボットと医療倫理', 'year': 2019}
    )

    assert first != second
