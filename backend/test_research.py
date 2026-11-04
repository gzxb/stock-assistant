import unittest
from datetime import datetime
from unittest.mock import patch
import httpx
from research import summarize,daily_history,TZ


class ResearchTests(unittest.TestCase):
    def test_returns_drawdown_and_unfinished_bar(self):
        rows=[['2026-10-26','10','10','10','10','100'],
              ['2026-10-27','12','12','12','12','100'],
              ['2026-10-28','9','9','9','9','100'],
              ['2026-10-29','10','10','10','10','100'],
              ['2026-10-30','11','11','11','11','100'],
              ['2026-11-02','12','12','12','12','200']]
        midday=summarize(rows,datetime(2026,11,2,14,tzinfo=TZ))
        self.assertEqual(midday['bar_count'],5)
        self.assertIsNone(midday['return_pct']['5'])
        closed=summarize(rows,datetime(2026,11,2,17,tzinfo=TZ))
        self.assertEqual(closed['return_pct']['5'],'20.00')
        self.assertEqual(closed['max_close_drawdown_pct'],'-25.00')
        self.assertEqual(closed['moving_average']['5'],'10.80')
        self.assertIsNone(closed['return_pct']['60'])

    def test_bad_bars_rejected(self):
        for rows in [[['2026-11-02','10','NaN','10','10','100']],
                     [['2026-11-02','10','10','9','10','100']],
                     [['2026-11-03','10','10','10','10','100']],
                     [['2026-11-02','10','10','10','10','100']]*2]:
            with self.subTest(rows=rows),self.assertRaises(ValueError):
                summarize(rows,datetime(2026,11,2,17,tzinfo=TZ))

    def test_no_unadjusted_fallback(self):
        response=httpx.Response(200,json={'data':{'sz000401':{'day':[['2026-10-30','1','1','1','1','1']]}}},request=httpx.Request('GET','https://example.invalid'))
        with patch('research.httpx.get',return_value=response),self.assertRaises(ValueError):
            daily_history('000401','SZ')


if __name__=='__main__':unittest.main()
