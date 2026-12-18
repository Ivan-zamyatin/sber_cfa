from datetime import date

from scripts.check_szko_panel import latest_release, members


def test_registration_number_survives_html_entities():
    html = "<table><tr><td>1</td><td>ПАО&nbsp;Банк</td><td> 01481 </td></tr></table>"
    assert members(html) == {"1481": "ПАО Банк"}


def test_publication_day_keeps_previous_list_at_opening():
    dates = [date(2024, 11, 2), date(2025, 10, 7)]
    assert latest_release(dates, date(2025, 10, 1)) == 0
    assert latest_release(dates, date(2025, 10, 7)) == 0
    assert latest_release(dates, date(2025, 11, 1)) == 1
