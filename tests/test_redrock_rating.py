from types import SimpleNamespace

from maaike.rating import rate_redrock_posts

SETTINGS = {
    "profile_name": "Red Rock Excel-score",
    "formula_key": "redrock_excel",
    "active": True,
    "redrock": {
        "instagram_views": 593,
        "linkedin_views": 643,
        "linkedin_clicks": 47,
        "good_ratio": 1.2,
        "average_ratio": 0.65,
    },
}


def _post(**kwargs):
    base = dict(post_id=1, platform="instagram", views=593, likes=0, comments=0, shares=0, saves=0, clicks=0)
    base.update(kwargs)
    return SimpleNamespace(**base)


def test_missing_views_stay_blank():
    rated = rate_redrock_posts([_post(post_id=1, views=None), _post(post_id=2, views=0)], SETTINGS)
    assert rated[1]["label"] == ""
    assert rated[1]["score_known"] is False
    assert rated[2]["label"] == ""


def test_instagram_score_matches_excel_shape():
    rated = rate_redrock_posts([_post(post_id=1)], SETTINGS)
    assert rated[1]["score"] == 0.35
    assert rated[1]["label"] == "Gemiddeld"


def test_median_bands_are_separate_per_platform():
    posts = [
        _post(post_id=1, views=593, likes=100, comments=20, shares=10, saves=10),
        _post(post_id=2, views=200, likes=0, comments=0, shares=0, saves=0),
        _post(post_id=3, platform="linkedin", views=643, likes=0, comments=0, shares=0, clicks=0),
    ]
    rated = rate_redrock_posts(posts, SETTINGS)
    assert rated[1]["label"] == "Goed"
    assert rated[2]["label"] == "Slecht"
    assert rated[3]["label"] == "Gemiddeld"
    assert rated[3]["score"] != rated[1]["score"]
