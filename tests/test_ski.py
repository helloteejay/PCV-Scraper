import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch
from datetime import datetime

spec = importlib.util.spec_from_file_location('ski_report',Path(__file__).parents[1]/'ski/report.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

class BriefingTests(unittest.TestCase):
    def test_excerpts_preserve_zero_counts(self):
        excerpt, _ = m.extract_report('<main><h2>Trails Open</h2><p>0/23</p><p>Closed for snowmaking</p></main>')
        self.assertIn('0/23',excerpt)
    def test_chunking_preserves_all_blocks(self):
        blocks = ['a'*50,'b'*50,'c'*50]
        self.assertEqual('\n\n'.join(m.chunks('\n\n'.join(blocks),110)),'\n\n'.join(blocks))
    def test_forecast_snow_cm_to_inches_and_tomorrow(self):
        class Response:
            def json(self):
                return {'daily_units':{'snowfall_sum':'cm'},'daily':{'time':['2026-12-02'],'temperature_2m_min':[20], 'temperature_2m_max':[30],'snowfall_sum':[2.54],'rain_sum':[0],'wind_speed_10m_max':[12]}}
        with patch.object(m,'get',return_value=Response()):
            self.assertIn('snow 1.0"',m.forecast({'lat':42,'lon':-73},datetime(2026,12,2).date()))
    def test_routes_over_cutoff_excluded_and_failures_visible(self):
        with patch.object(m,'route',side_effect=lambda r,o: (_ for _ in ()).throw(ValueError()) if r['name']=='Catamount' else (200,4)):
            report=m.build(datetime(2026,12,1,10,tzinfo=m.ET),(40.774,-73.960),3,5)
        self.assertEqual('',report)
    def test_secondary_status_ignores_boilerplate(self):
        class Response:
            text = '<p>Last Updated: Dec 01. only recorded during opening to closing dates. Closed · Shawnee is closed. Projected reopening: Dec 18. Recent Snowfall 0 inches</p>'
        with patch.object(m,'get',return_value=Response()):
            result=m.secondary_report({'secondary':'https://example.com'})
        self.assertIn('Closed · Shawnee',result)
        self.assertNotIn('Recent Snowfall',result)
    def test_skiability_filter(self):
        now=datetime(2026,12,1,10,tzinfo=m.ET)
        good='Updated Dec 01: Open · Trails Open 8/23 Lifts Open 2/9'
        self.assertTrue(m.skiable_tomorrow('Open daily',good,now))
        for status in ['Updated Dec 01: Closed · Projected reopening Dec 18',
                       'Updated Dec 01: Open · Trails Open 0/23 Lifts Open 0/9',
                       'Updated Mar 23: Open · Trails Open 8/23 Lifts Open 2/9',
                       'Secondary operating status unavailable.']:
            self.assertFalse(m.skiable_tomorrow('Open daily',status,now))
        for official in ['STALE Open daily','Open daily. Closed tomorrow', 'Schedule unavailable']:
            self.assertFalse(m.skiable_tomorrow(official,good,now))
    def test_empty_report_never_sends(self):
        with patch.object(m,'build',return_value=''),patch.object(m,'send') as sender,patch.object(m.sys,'argv',['report.py','--send']):
            m.main()
        sender.assert_not_called()
    def test_delivery_failures_raise(self):
        with patch.dict(m.os.environ,{'TELEGRAM_BOT_TOKEN':'test','TELEGRAM_CHAT_ID':'test'}),patch.object(m.requests,'post',side_effect=m.requests.Timeout()):
            with self.assertRaisesRegex(RuntimeError,'delivery failed'):
                m.send('test')

if __name__=='__main__': unittest.main()
