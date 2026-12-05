import unittest

import pandas as pd

from scripts.research import collect_drivers_daily as drivers


def hourly(day, hours, speed=10.0, direction=90.0, msl=1010.0):
    times = [f'{day}T{h:02d}:00' for h in range(hours)]
    return dict(time=times, wind_speed_10m=[speed] * hours, wind_direction_10m=[direction] * hours,
                pressure_msl=[msl] * hours)


class DailyCoastTests(unittest.TestCase):
    def test_east_wind_uses_the_training_projection(self):
        # direction is where the wind comes from: 90 degrees gives u=-10, v=0
        day = drivers.daily_coast(hourly('2026-12-01', 24), before='2026-12-05').loc['2026-12-01']
        self.assertAlmostEqual(day.onshore, 8.9101, places=3)
        self.assertAlmostEqual(day['along'], -4.5399, places=3)
        self.assertAlmostEqual(day.msl, 1010.0)

    def test_day_with_fewer_than_20_hours_is_dropped(self):
        self.assertEqual(len(drivers.daily_coast(hourly('2026-12-01', 19), before='2026-12-05')), 0)

    def test_today_and_later_are_not_observed_days(self):
        self.assertEqual(len(drivers.daily_coast(hourly('2026-12-05', 24), before='2026-12-05')), 0)

    def test_missing_hours_do_not_count(self):
        data = hourly('2026-12-01', 24)
        data['wind_direction_10m'][:5] = [None] * 5
        self.assertEqual(len(drivers.daily_coast(data, before='2026-12-05')), 0)


class DailyRainTests(unittest.TestCase):
    def test_only_complete_past_days_with_a_value(self):
        data = dict(time=['2026-12-03', '2026-12-04', '2026-12-05'], precipitation_sum=[1.5, None, 3.0])
        rain = drivers.daily_rain(data, before='2026-12-05')
        self.assertEqual(rain.to_dict(), {pd.Timestamp('2026-12-03'): 1.5})


if __name__ == '__main__':
    unittest.main()
