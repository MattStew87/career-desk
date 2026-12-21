import sqlite3
from tools.failure_report import report


def test_failure_report_groups_without_exposing_private_details():
 connection = sqlite3.connect(':memory:')
 connection.executescript('CREATE TABLE event(kind,text); CREATE TABLE setting(key,value);')
 connection.executemany('INSERT INTO event VALUES(?,?)', [
  ('submission_blocked', 'CAPTCHA for private@example.com https://private.test'),
  ('submission_blocked', 'captcha for another person'),
  ('added', 'private job')])
 result = report(connection)
 assert result['groups'][0]['count'] == 2
 assert result['groups'][0]['category'] == 'verification'
 assert 'private' not in str(result)
 assert connection.execute('SELECT count(*) FROM event').fetchone()[0] == 3


def test_failure_report_handles_malformed_reader_settings():
 connection = sqlite3.connect(':memory:')
 connection.executescript('CREATE TABLE event(kind,text); CREATE TABLE setting(key,value);')
 connection.executemany('INSERT INTO setting VALUES(?,?)', [
  ('reader_attempt:one', 'invalid'), ('reader_attempt:two', '[]'),
  ('company_board_checks', '{"example":null}')])
 result = report(connection)
 assert result['groups'][0]['category'] == 'malformed_state'
 assert result['groups'][0]['count'] == 2
