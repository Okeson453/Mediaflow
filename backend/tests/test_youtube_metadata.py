from app.youtube_metadata import normalize_youtube_metadata


def test_hashtags_are_unique_safe_and_capped_at_five():
    m = normalize_youtube_metadata({"title":"T", "description":"Body", "hashtags":["#Faith", "Faith", "Bible study", "Hope", "Love", "Grace", "Extra"], "tags":[]}, append_hashtags=True)
    assert m["hashtags"] == ["Faith", "BibleStudy", "Hope", "Love", "Grace"]
    assert m["description"].count("#Faith") == 1
    assert "#Bible study" not in m["description"]


def test_tag_budget_counts_quotes_and_commas():
    tags = ["multi word tag"] * 30
    m = normalize_youtube_metadata({"title":"T", "description":"", "tags":tags})
    serialized_cost = sum(len(x) + (2 if " " in x else 0) for x in m["tags"]) + max(0, len(m["tags"])-1)
    assert serialized_cost <= 480


def test_invalid_category_defaults_to_22():
    assert normalize_youtube_metadata({"title":"T", "category_id":"Education"})["category_id"] == "22"


def test_body_truncated_before_hashtags_and_hashtags_survive():
    m = normalize_youtube_metadata({"title":"T", "description":"x"*6000, "hashtags":["Faith"]}, append_hashtags=True)
    assert len(m["description"].encode()) <= 4900
    assert m["description"].endswith("#Faith")


def test_part_suffix_replaced_and_single_part_has_no_suffix():
    multi = normalize_youtube_metadata({"title":"Title | Part 9", "description":"Part 9"}, 1, 3)
    single = normalize_youtube_metadata({"title":"Title | Part 9", "description":"Part 1 of 1."}, 1, 1)
    assert multi["title"] == "Title | Part 1"
    assert single["title"] == "Title"
    assert "Part 1 of 1" not in single["description"]


def test_metadata_defaults_and_limits():
    m = normalize_youtube_metadata({"title":"T", "hashtags":[str(i) for i in range(20)], "category_id":"22"})
    assert len(m["hashtags"]) <= 5


def test_generation_normalizes_but_does_not_append_hashtags_to_description():
    m = normalize_youtube_metadata({"title":"T", "description":"Transcript body #Faith", "hashtags":["Faith"]})
    assert m["description"] == "Transcript body"
    assert m["hashtags"] == ["Faith"]



def test_manual_patch_merges_existing_metadata_before_normalization():
    from pathlib import Path
    source = (Path(__file__).parents[1] / "app" / "main.py").read_text()
    assert 'metadata_values = {"title": segment.title' in source
    assert 'metadata_values.update(p.model_dump(exclude_unset=True))' in source
    assert 'normalize_youtube_metadata(metadata_values, segment.segment_number, segment.total_segments)' in source
