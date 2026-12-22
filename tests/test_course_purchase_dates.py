from salon_web import course_purchase_date


def test_purchase_time_uses_uk_daylight_saving():
    assert course_purchase_date('2026-12-22T06:19:50Z') == '22 Dec 2026 at 06:19 GMT'
    assert course_purchase_date('2026-06-30T23:30:00Z') == '01 Jul 2026 at 00:30 BST'


def test_unpaid_or_unknown_time_is_not_invented():
    assert course_purchase_date(None) is None
    assert course_purchase_date('') is None
    assert course_purchase_date('invalid') is None
