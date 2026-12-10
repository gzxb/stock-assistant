"""Current storage contract. Older databases must be converted before use."""
import json

VERSION = 1204
TABLES = {'settings', 'snapshots', 'transactions', 'analyses', 'holding_strategies',
          'fund_positions', 'alert_rules', 'alert_events', 'recap_runs', 'previews',
          'trade_previews', 'transaction_changes'}


def validate(connection, *, expected_version=VERSION):
    if connection.execute('PRAGMA user_version').fetchone()[0] != expected_version:
        raise ValueError('数据库格式不匹配，请使用已完成格式转换的新版数据库或备份；当前数据未更改。')
    tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not TABLES.issubset(tables):
        raise ValueError('数据库缺少必要的数据表')
    if 'purpose' not in {row[1] for row in connection.execute('PRAGMA table_info(analyses)')}:
        raise ValueError('分析记录结构不完整')
    saved = dict(connection.execute("SELECT id,body FROM settings WHERE id IN ('ledger_opening','funds_estimate')"))
    if connection.execute('SELECT 1 FROM snapshots LIMIT 1').fetchone() and 'ledger_opening' not in saved:
        raise ValueError('持仓起点缺失，请从完整备份恢复')
    try:
        if 'ledger_opening' in saved:
            opening = json.loads(saved['ledger_opening'])
            if opening['cash'] is not None or 'cash_unconfirmed' in opening:
                raise ValueError('持仓起点格式不匹配')
            if not isinstance(opening['cash_flow'], str):
                raise ValueError('交易收支格式不匹配')
            for position in opening['positions']:
                if 'total_cost' not in position:
                    raise ValueError('持仓成本字段缺失')
        if 'funds_estimate' in saved and 'transaction_version' not in json.loads(saved['funds_estimate']):
            raise ValueError('资金确认字段缺失')
    except (KeyError, TypeError, json.JSONDecodeError):
        raise ValueError('数据库记录格式不完整')
    if connection.execute("SELECT 1 FROM holding_strategies WHERE kind IN ('fund','etf') AND (strategy NOT IN ('pending','defensive','broad_market','overseas','sector') OR exit_plan NOT IN ('none','maintain','observe','redeem')) LIMIT 1").fetchone():
        raise ValueError('基金策略格式无效，请使用当前格式的配置用途')
