import pytest

from backend.database import Database, _get_effective_reference_status
from backend.export import _effective_status


@pytest.mark.parametrize('title,found_title,verified', [
    ('AIによる架空都市の降雪量予測', 'AIロボットと医療倫理', False),
    ('ＡＩロボットと医療倫理', 'AIロボットと医療倫理', True),
    ('', '', False),
])
def test_history_and_export_require_a_nonempty_matching_title(title, found_title, verified):
    ref = {
        'status': 'hallucination', 'title': title, 'year': 2019, 'authors': ['T. Author'],
        'hallucination_assessment': {
            'verdict': 'LIKELY', 'link': 'https://doi.org/10.7248/jjrhi.58.343',
            'found_title': found_title, 'found_year': '2019', 'found_authors': 'T. Author',
        },
    }
    assert _get_effective_reference_status(ref, True) == ('verified' if verified else 'hallucination')
    assert _effective_status(ref) == ('verified' if verified else 'hallucinated')


def test_distinct_japanese_titles_have_distinct_seen_reference_keys():
    first = Database.reference_identity_key({'title': 'AIによる架空都市の降雪量予測', 'year': 2019})
    second = Database.reference_identity_key({'title': 'ＡＩロボットと医療倫理', 'year': 2019})

    assert first == 'title:aiによる架空都市の降雪量予測:2019'
    assert second == 'title:aiロボットと医療倫理:2019'
