import unittest
from unittest.mock import patch
import httpx
from app import stock_quote, QuoteUnavailable


def tencent_response(code='000401', price='3.33', stamp='20261102161500'):
    fields=['']*33
    for index,value in {1:'金隅冀东',2:code,3:price,4:'3.25',30:stamp,32:'2.46'}.items():
        fields[index]=value
    return httpx.Response(200,content=('v_sz000401="'+'~'.join(fields)+'";').encode('gbk'),
                          request=httpx.Request('GET','https://qt.gtimg.cn'))


class QuoteTests(unittest.TestCase):
    def test_primary_success_does_not_request_backup(self):
        response=httpx.Response(200,json={'data':{'f57':'000401','f43':3.33,'f86':1793607300}},
                                request=httpx.Request('GET','https://push2.eastmoney.com'))
        with patch('app.httpx.get',return_value=response) as request:
            result=stock_quote('000401','SZ')
        self.assertEqual(result['source'],'东方财富')
        self.assertEqual(request.call_count,1)

    def test_disconnection_falls_back_with_original_timestamp(self):
        with patch('app.httpx.get',side_effect=[httpx.RemoteProtocolError('disconnect'),tencent_response()]):
            result=stock_quote('000401','SZ')
        self.assertEqual(result['price'],'3.33')
        self.assertEqual(result['name'],'金隅冀东')
        self.assertEqual(result['source'],'腾讯行情')
        self.assertEqual(result['source_time'],'2026-11-02T16:15:00+08:00')

    def test_bad_backup_is_rejected_and_errors_are_sanitized(self):
        for params in [{'code':'000402'},{'price':'NaN'},{'price':'0'},{'price':'oops'},{'stamp':'bad'}]:
            with self.subTest(params=params), patch('app.httpx.get',side_effect=[
                    httpx.ReadTimeout('private transport details'),tencent_response(**params)]):
                with self.assertRaises(QuoteUnavailable) as error:
                    stock_quote('000401','SZ')
                self.assertIn('东方财富：请求超时',str(error.exception))
                self.assertIn('腾讯行情：报价数据无效',str(error.exception))
                self.assertNotIn('private',str(error.exception))

    def test_unsupported_market_never_requests(self):
        with patch('app.httpx.get') as request, self.assertRaises(QuoteUnavailable):
            stock_quote('000401','OTC')
        request.assert_not_called()


if __name__=='__main__':
    unittest.main()
