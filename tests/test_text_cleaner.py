from services.text_cleaner import clean_text


def test_rejoins_word_split_across_lines():
    assert clean_text("data is pro-\ncessed daily") == "data is processed daily"


def test_rejoins_split_word_with_spaces_around_line_break():
    assert clean_text("self-   \n   perpetuating") == "selfperpetuating"


def test_collapses_whitespace_and_trims():
    assert clean_text("  Threads   can\n\nbe\tcreated  ") == "Threads can be created"


def test_keeps_normal_hyphens_on_one_line():
    assert clean_text("a well-known pattern") == "a well-known pattern"


def test_empty_text():
    assert clean_text("   \n  ") == ""
