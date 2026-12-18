"""Synthetic transcript coverage; these tests never read real session stores."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest


PATH = Path(__file__).resolve().parents[1] / '.claude/skills/flow-resume/scripts/harvest.py'
spec = importlib.util.spec_from_file_location('resume_task_harvest', PATH)
harvest = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = harvest
spec.loader.exec_module(harvest)


def prepare(monkeypatch, tmp_path):
    monkeypatch.setattr(harvest.Path, 'home', staticmethod(lambda: tmp_path / 'profile'))
    monkeypatch.setattr(harvest, 'probe', lambda: {})
    for key in ('CODEX_HOME', 'CLAUDE_CONFIG_DIR'):
        monkeypatch.delenv(key, raising=False)


def test_export_recovery_redacts_reports_and_preserves_input(tmp_path, monkeypatch):
    prepare(monkeypatch, tmp_path)
    transcript = tmp_path / 'export.md'
    secret = 'sk-' + 'a' * 25
    transcript.write_text('# unfinished work\n## User\nContinue the renderer fix.\n## Assistant\nNext steps:\n- Verify IPC.\n' + secret)
    original = transcript.read_bytes()
    out = tmp_path / 'scratch'
    monkeypatch.setattr(sys, 'argv', ['harvest', '--sources', 'md', '--md', str(transcript), '--out', str(out), '--no-git'])
    harvest.main()
    payload = json.loads((out / 'candidates.json').read_text())
    session = payload['projects'][0]['sessions'][0]
    assert session['first_ask'] == 'Continue the renderer fix.'
    assert any('Verify IPC' in candidate['text'] for candidate in session['candidates'])
    assert secret not in (out / 'candidates.json').read_text()
    assert secret not in (out / 'digest.md').read_text()
    assert transcript.read_bytes() == original


def test_profile_discovery_is_explicit(tmp_path, monkeypatch):
    prepare(monkeypatch, tmp_path)
    harvest.PROFILE_ROOTS[:] = []
    assert harvest.homes() == [tmp_path / 'profile']
    harvest.PROFILE_ROOTS[:] = [tmp_path / 'explicit-profile']
    assert harvest.homes() == [tmp_path / 'profile', tmp_path / 'explicit-profile']
    harvest.PROFILE_ROOTS[:] = []


def test_output_cannot_overwrite_session_stores(tmp_path, monkeypatch):
    prepare(monkeypatch, tmp_path)
    out = tmp_path / 'profile/.codex/sessions'
    monkeypatch.setattr(sys, 'argv', ['harvest', '--sources', 'md', '--out', str(out), '--no-git'])
    with pytest.raises(SystemExit) as error:
        harvest.main()
    assert error.value.code == 2
    assert not out.exists()


def test_redaction_covers_metadata_and_resume_arguments_are_quoted():
    token = 'sk-' + 'b' * 25
    assert token not in json.dumps(harvest.redact_report({'path': token, 'nested': [{'title': token}]}))
    session = harvest.Session(tool='codex', sid="session'; injected", path='synthetic')
    command = harvest.resume_cmd(session)
    assert command.startswith('codex resume ')
    if harvest.os.name == 'nt':
        assert command == "codex resume 'session''; injected'"
    else:
        assert harvest.shlex.split(command) == ['codex', 'resume', session.sid]


def _harvest_workspace(tmp_path, monkeypatch, workspace):
    prepare(monkeypatch, tmp_path)
    transcript = tmp_path / 'export.md'
    transcript.write_text(
        '# Chat export\n\n- Harness: Claude Code\n- Transcript: session-1\n'
        f'- Workspace: {workspace}\n- Resume: claude --resume session-1\n\n'
        '## User\n\nContinue the renderer fix.\n\n## Assistant\n\nNext steps:\n- Verify IPC.\n', encoding='utf-8')
    out = tmp_path / 'scratch'
    monkeypatch.setattr(sys, 'argv', ['harvest', '--sources', 'md', '--md', str(transcript), '--out', str(out), '--no-git'])
    harvest.main()
    payload = json.loads((out / 'candidates.json').read_text(encoding='utf-8'))
    return payload['projects'][0]['sessions'][0], (out / 'digest.md').read_text(encoding='utf-8')


def _resume_session_1():
    return "claude --resume 'session-1'" if harvest.os.name == 'nt' else 'claude --resume session-1'


def test_missing_session_folder_is_marked_and_not_entered(tmp_path, monkeypatch):
    workspace = tmp_path / 'renamed-away'
    session, digest = _harvest_workspace(tmp_path, monkeypatch, workspace)
    assert session['resume_cmd'] == _resume_session_1()
    assert session['project_missing'] is True
    assert f'- folder missing: `{workspace}`' in digest
    assert 'Set-Location' not in digest and '`cd ' not in digest


def test_missing_folder_inside_another_repository_is_marked(tmp_path, monkeypatch):
    (tmp_path / 'outer' / '.git').mkdir(parents=True)
    workspace = tmp_path / 'outer' / 'old-name'
    session, digest = _harvest_workspace(tmp_path, monkeypatch, workspace)
    assert session['resume_cmd'] == _resume_session_1()
    assert session['project_missing'] is True
    assert f'- folder missing: `{workspace}`' in digest


def test_existing_subfolder_still_resumes_from_its_repository_root(tmp_path, monkeypatch):
    repo = tmp_path / 'repo'
    (repo / '.git').mkdir(parents=True)
    (repo / 'sub').mkdir()
    session, digest = _harvest_workspace(tmp_path, monkeypatch, repo / 'sub')
    assert session['project_missing'] is False
    assert str(repo) in session['resume_cmd'] and str(repo / 'sub') not in session['resume_cmd']
    assert 'folder missing' not in digest


def test_existing_session_folder_keeps_its_resume_command(tmp_path, monkeypatch):
    workspace = tmp_path / 'checkout'
    workspace.mkdir()
    session, digest = _harvest_workspace(tmp_path, monkeypatch, workspace)
    if harvest.os.name == 'nt':
        expected = f"Set-Location -LiteralPath '{workspace}'; {_resume_session_1()}"
    else:
        expected = f'cd {harvest.shlex.quote(str(workspace))} && {_resume_session_1()}'
    assert session['resume_cmd'] == expected
    assert f'- resume: `{expected}`' in digest
    assert 'folder missing' not in digest


def _session(*turns):
    s = harvest.Session('claude-code', 'sid', 'path')
    s.turns = [harvest.Turn(role, text) for role, text in turns]
    return s


def test_trailing_local_command_is_not_an_unanswered_ask():
    s = _session(('user', 'Fix the renderer.'), ('assistant', 'Fixed and tested.'), ('user', '/export'))
    cands = harvest.extract(s)
    assert not [c for c in cands if c['kind'] == 'unanswered-ask']
    assert harvest.thread_state(s, cands) != 'awaiting-reply'


def test_ask_before_a_trailing_local_command_stays_unanswered():
    s = _session(('assistant', 'Which branch?'), ('user', 'Use the release branch.'), ('user', '/export'))
    asks = [c for c in harvest.extract(s) if c['kind'] == 'unanswered-ask']
    assert [c['text'] for c in asks] == ['Use the release branch.']


def test_skill_commands_that_share_a_prefix_still_count_as_asks():
    s = _session(('assistant', 'Done.'), ('user', '/status-report'))
    assert [c['text'] for c in harvest.extract(s) if c['kind'] == 'unanswered-ask'] == ['/status-report']


def _claude_jsonl(tmp_path, rows):
    path = tmp_path / 'session.jsonl'
    path.write_text('\n'.join(json.dumps({'type': role, 'sessionId': 'sid', 'message': {'content': text}})
                              for role, text in rows), encoding='utf-8')
    return harvest.parse_claude(path)


def test_claude_interruption_clears_once_the_agent_replies_again(tmp_path):
    s = _claude_jsonl(tmp_path, [('user', 'Fix it.'), ('user', '[Request interrupted by user]'),
                                 ('user', 'Carry on.'), ('assistant', 'Done and tested.')])
    assert not s.interrupted


def test_claude_interruption_at_the_end_is_kept(tmp_path):
    s = _claude_jsonl(tmp_path, [('user', 'Fix it.'), ('assistant', 'Working.'),
                                 ('user', '[Request interrupted by user]')])
    assert s.interrupted


CLAUDE_EXPORT = '\n'.join([
    ' ▐▛███▛█   Claude Code v2.1.351',
    '▝▜██████▀  Opus 5.5 · Claude Max',
    ' ▝▝   ▝▝   D:\\src\\gallery',
    '',
    '  ⎿  Referenced file docs\\plan.md',
    '',
    '> fix the thumbnail cache and run the tests                                    ',
    '  please, then tell me                                                         ',
    '',
    '● I\'ll read the cache module first.',
    '',
    '  Read 2 files, ran 1 shell command (ctrl+o to expand)',
    '',
    '● Bash(pytest tests/test_cache.py -q)',
    '  ⎿  3 passed',
    '',
    '● The cache is fixed and 3 tests pass.',
    '',
    '✻ Brewed for 1m 2s · done 18:32',
    '',
    '※ recap: the cache is fixed and tested.',
    '  Nothing else is left.',
    '',
    '> y                                                                             ',
    '',
    '  Created PR #12 (ctrl+o to expand)',
    '',
    '● PR #12 is open.',
])


@pytest.mark.parametrize('marker', ['●', '⏺'])
def test_claude_export_splits_prompts_and_assistant_turns(tmp_path, marker):
    path = tmp_path / '2026-12-17-120000-fix-the-thumbnail-cache.txt'
    path.write_text(CLAUDE_EXPORT.replace('●', marker), encoding='utf-8')
    s = harvest.parse_md(path, None)
    assert s.tool == 'claude-code (export)'
    assert s.project == 'D:\\src\\gallery'
    users = [t.text for t in s.turns if t.role == 'user']
    assert users == ['fix the thumbnail cache and run the tests\n  please, then tell me', 'y']
    texts = [t.text for t in s.turns if t.role == 'assistant']
    assert texts[-1] == 'PR #12 is open.'
    assert 'Created PR #12 (ctrl+o to expand)' in texts
    assert 'Read 2 files, ran 1 shell command (ctrl+o to expand)' in texts[0]
    assert '3 passed' in texts[1]
    joined = '\n'.join(t.text for t in s.turns)
    assert 'Brewed' not in joined and 'recap' not in joined and 'Nothing else' not in joined
    assert 'Referenced file' not in joined and 'Claude Code v' not in joined


def test_a_document_with_bullets_is_not_read_as_a_claude_export(tmp_path):
    path = tmp_path / 'notes.md'
    path.write_text('# Notes\n\n● first point\n● second point\n', encoding='utf-8')
    s = harvest.parse_md(path, None)
    assert s.tool != 'claude-code (export)'
    assert not [t for t in s.turns if t.role == 'user']


NATIVE_EXPORT = '\n'.join([
    '# Antigravity conversation',
    '',
    '- **Conversation ID:** `6c53-demo`',
    '- **Workspace:** `D:\\src\\gallery`',
    '- **Exported:** `2026-11-23 08:04:20-06:00`',
    '',
    '## User (2026-11-23T06:07:18Z)',
    '',
    'set up the missing tools',
    '',
    '## Activity',
    '',
    '- `read_file` (`mcp_config.json`)',
    '- `edit_file` (`mcp_config.json`)',
    '',
    '## Assistant (2026-11-23T06:16:00Z)',
    '',
    'Configured three servers.',
    '',
    '```text',
    '## User (not a turn: inside a fence)',
    '```',
    '',
    '## Reasoning',
    '',
    'thinking that should not be dialogue',
    '',
    '## User (2026-11-23T06:22:06Z)',
    '',
    'thanks',
])


@pytest.mark.parametrize('harness', ['Antigravity', 'Codex'])
def test_native_markdown_export_reads_fields_and_turns(tmp_path, harness):
    path = tmp_path / '2026-11-23-080420-session.md'
    path.write_text(NATIVE_EXPORT.replace('Antigravity', harness), encoding='utf-8')
    s = harvest.parse_md(path, None)
    assert s.tool == f'{harness.lower()} (export)'
    assert s.sid == '6c53-demo'
    assert s.project == 'D:\\src\\gallery'
    assert s.started.year == 2026 and s.started.month == 11 and s.started.day == 23
    assert [(t.role, t.text.splitlines()[0]) for t in s.turns] == [
        ('user', 'set up the missing tools'), ('assistant', 'Configured three servers.'), ('user', 'thanks')]
    joined = '\n'.join(t.text for t in s.turns)
    assert 'read_file' not in joined and 'thinking' not in joined
    assert '## User (not a turn: inside a fence)' in joined
