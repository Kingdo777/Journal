"""Mainland China's nationwide holidays and compensatory working weekends."""
from datetime import date, timedelta


# Annual State Council notices:
# https://www.gov.cn/zhengce/zhengceku/202411/content_6986383.htm
# https://www.gov.cn/zhengce/zhengceku/202511/content_7047091.htm
# https://chinajob.mohrss.gov.cn/h5/c/2026-11-09/635850.shtml
# Each row contains the holiday name, inclusive break, and makeup workdays.
_ANNUAL_SCHEDULES = {
    2025: (
        ("元旦", "01-01", "01-01", ()),
        ("春节", "01-28", "02-04", ("01-26", "02-08")),
        ("清明节", "04-04", "04-06", ()),
        ("劳动节", "05-01", "05-05", ("04-27",)),
        ("端午节", "05-31", "06-02", ()),
        ("国庆节、中秋节", "10-01", "10-08", ("09-28", "10-11")),
    ),
    2026: (
        ("元旦", "01-01", "01-03", ("01-04",)),
        ("春节", "02-15", "02-23", ("02-14", "02-28")),
        ("清明节", "04-04", "04-06", ()),
        ("劳动节", "05-01", "05-05", ("05-09",)),
        ("端午节", "06-19", "06-21", ()),
        ("中秋节", "09-25", "09-27", ()),
        ("国庆节", "10-01", "10-07", ("09-20", "10-10")),
    ),
    2027: (
        ("元旦", "01-01", "01-03", ()),
        ("春节", "02-05", "02-13", ("01-31", "02-14")),
        ("清明节", "04-03", "04-05", ()),
        ("劳动节", "05-01", "05-05", ("05-08",)),
        ("端午节", "06-09", "06-09", ()),
        ("中秋节", "09-15", "09-15", ()),
        ("国庆节", "10-01", "10-07", ("09-26", "10-09")),
    ),
}
ANNOUNCED_YEARS = tuple(_ANNUAL_SCHEDULES)

# Dates from the Gregorian/lunar conversion tables (including Qingming):
# https://www.hko.gov.hk/tc/gts/time/conversion.htm
# Spring Festival (eve through the third lunar day), Qingming, Dragon Boat, Mid-Autumn.
# National statutory dates: https://app.www.gov.cn/govdata/gov/202411/12/521605/article.html
_STATUTORY_DATES = {
    2028: ("01-25", "01-28", "04-04", "05-28", "10-03"),
    2029: ("02-12", "02-15", "04-04", "06-16", "09-22"),
    2030: ("02-02", "02-05", "04-05", "06-05", "09-12"),
    2031: ("01-22", "01-25", "04-05", "06-24", "10-01"),
    2032: ("02-10", "02-13", "04-04", "06-12", "09-19"),
    2033: ("01-30", "02-02", "04-04", "06-01", "09-08"),
    2034: ("02-18", "02-21", "04-05", "06-20", "09-27"),
    2035: ("02-07", "02-10", "04-05", "06-10", "09-16"),
    2036: ("01-27", "01-30", "04-04", "05-30", "10-04"),
}


def _calendar_days():
    days = {}

    def holiday(year, name, start, end):
        day = date.fromisoformat(f"{year}-{start}")
        last = date.fromisoformat(f"{year}-{end}")
        while day <= last:
            key = day.isoformat()
            label = days[key]["name"] + "、" + name if key in days else name
            days[key] = {"kind": "holiday", "name": label}
            day += timedelta(days=1)

    for year, rows in _ANNUAL_SCHEDULES.items():
        for name, start, end, makeup in rows:
            holiday(year, name, start, end)
            for key in makeup:
                days[f"{year}-{key}"] = {"kind": "workday", "name": name}
    for year, (eve, third, qingming, dragon_boat, mid_autumn) in _STATUTORY_DATES.items():
        holiday(year, "元旦", "01-01", "01-01")
        holiday(year, "春节", eve, third)
        holiday(year, "清明节", qingming, qingming)
        holiday(year, "劳动节", "05-01", "05-02")
        holiday(year, "端午节", dragon_boat, dragon_boat)
        holiday(year, "中秋节", mid_autumn, mid_autumn)
        holiday(year, "国庆节", "10-01", "10-03")
    return days


SPECIAL_DAYS = _calendar_days()


def is_rest_day(day: date) -> bool:
    special = SPECIAL_DAYS.get(day.isoformat())
    return special["kind"] == "holiday" if special else day.weekday() >= 5
