import unittest
from unittest.mock import patch
from research_sources import fund_lookthrough

def node(children=(),target=None,date='2026-09-30',stocks=()):
    return dict(status='available',url='https://example.invalid',report_date=date,stocks=list(stocks),
                disclosed_funds=[dict(code=c,name=c,weight_pct='10') for c in children],linked_etf=target)

class LookthroughTests(unittest.TestCase):
    def run_graph(self,graph):
        calls=[]
        def collect(name,code,market):
            self.assertEqual(name,'fund_holdings');calls.append(code);return graph[code]
        with patch('research_sources.collect',side_effect=collect):result=fund_lookthrough('000001','OTC')
        return result,calls

    def test_nested_linked_etf_preserves_unknown_weights_and_dates(self):
        result,calls=self.run_graph({'000001':node(['000002']),
            '000002':node(target='000003',date='2026-06-30'),'000003':node(stocks=[{'code':'600000'}])})
        self.assertEqual(calls,['000001','000002','000003'])
        self.assertIsNone(result['edges'][1]['parent_weight_pct'])
        self.assertEqual(result['edges'][1]['parent_report_date'],'2026-06-30')
        self.assertEqual(result['edges'][1]['child_report_date'],'2026-09-30')
        self.assertFalse(result['complete_portfolio'])

    def test_shared_node_reused_and_cross_branch_cycle_stopped(self):
        result,calls=self.run_graph({'000001':node(['000002','000003']),
            '000002':node(['000003']),'000003':node(['000002'])})
        self.assertEqual(len(calls),3)
        self.assertTrue(any(e.get('reason')=='cycle' for e in result['edges']))

    def test_depth_and_request_limits(self):
        graph={f'{i:06}':node([f'{i+1:06}']) for i in range(1,6)}
        result,calls=self.run_graph(graph)
        self.assertEqual(len(calls),4)
        self.assertEqual(result['edges'][-1]['reason'],'depth_limit')
        graph={'000001':node([f'{i:06}' for i in range(2,14)])}
        graph.update({f'{i:06}':node(['000014']) for i in range(2,12)})
        graph['000014']=node(['000015'])
        result,calls=self.run_graph(graph)
        self.assertEqual(len(calls),12)
        self.assertTrue(any(e.get('reason')=='branch_limit' for e in result['edges']))
        self.assertTrue(any(e.get('reason')=='node_limit' for e in result['edges']))

    def test_child_failure_and_time_budget_are_explicit(self):
        result,calls=self.run_graph({'000001':node(['000002','000003']),
            '000002':dict(status='unavailable',reason='连接失败'),'000003':node()})
        self.assertEqual(result['available_nodes'],2)
        self.assertEqual(result['incomplete_edges'],1)
        with patch('research_sources.collect',return_value=node(['000002'])) as loader,patch('research_sources.time.monotonic',side_effect=[0,31]):
            result=fund_lookthrough('000001','OTC')
        self.assertEqual(loader.call_count,1)
        self.assertEqual(result['edges'][0]['reason'],'time_limit')

    def test_disclosed_target_not_duplicated_and_root_failure(self):
        result,calls=self.run_graph({'000001':node(['000002'],target='000002'),'000002':node()})
        self.assertEqual(len(result['edges']),1)
        self.assertEqual(result['edges'][0]['parent_weight_pct'],'10')
        with patch('research_sources.collect',return_value=dict(status='unavailable')):
            with self.assertRaises(ValueError):fund_lookthrough('000001','OTC')
