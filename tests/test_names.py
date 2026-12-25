import pytest

from core.names import canonical_bookmaker, exchange_sport


@pytest.mark.parametrize("name", ["Ladbrokes", "ladbrokes", "ladbrokes_uk", " Ladbrokes UK "])
def test_uk_bookmaker_names_share_one_form(name):
    assert canonical_bookmaker(name) == "ladbrokes"


def test_spaced_names_match_api_keys_and_other_operators_stay_separate():
    assert canonical_bookmaker("William Hill") == canonical_bookmaker("williamhill")
    assert canonical_bookmaker("ladbrokes_au") != canonical_bookmaker("ladbrokes_uk")
    assert canonical_bookmaker("betfair_sb_uk") != canonical_bookmaker("betfair_ex_uk")


@pytest.mark.parametrize(
    ("key", "sport"),
    [
        ("soccer_epl", "soccer"),
        ("tennis_atp_aus_open_singles", "tennis"),
        ("rugbyunion_six_nations", "rugby_union"),
        ("soccer", "soccer"),
        ("rugby_union", "rugby_union"),
        ("7522", "7522"),
    ],
)
def test_exchange_sport(key, sport):
    assert exchange_sport(key) == sport
