"""Shell setup must be explicit, user-scoped, and repeatable."""

import shutil
import subprocess
import sys

import pytest

from kwconf._cli import autocomplete as setup
from kwconf._cli.main import KwconfModal


@pytest.fixture
def shell_home(tmp_path, monkeypatch):
    home = tmp_path / 'home with spaces'
    home.mkdir()
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setenv('USERPROFILE', str(home))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(home / 'config'))
    monkeypatch.setenv('SHELL', '/bin/bash')
    monkeypatch.delenv('ZDOTDIR', raising=False)
    return home


def test_status_without_backend(shell_home, monkeypatch, capsys):
    monkeypatch.setattr(setup, '_backend_available', lambda: False)
    assert KwconfModal.main(argv=['autocomplete']) == 0
    output = capsys.readouterr().out
    assert 'argcomplete: missing' in output
    assert 'kwconf autocomplete install --shell=bash' in output
    assert not list(shell_home.iterdir())
    assert KwconfModal.main(argv=['autocomplete', 'shellcode']) == 1
    captured = capsys.readouterr()
    assert not captured.out
    assert 'argcomplete is not installed' in captured.err
    assert not list(shell_home.iterdir())


@pytest.mark.parametrize('shell', ['bash', 'zsh'])
def test_install_is_idempotent(shell_home, monkeypatch, capsys, shell):
    if shell == 'zsh':
        monkeypatch.setenv('ZDOTDIR', str(shell_home / 'zsh'))
    monkeypatch.setattr(setup, '_backend_available', lambda: True)
    monkeypatch.setattr(
        setup, '_shellcode', lambda shell: '# fake shell code\n'
    )
    hook, rcfile = setup._paths(shell)
    rcfile.parent.mkdir(parents=True, exist_ok=True)
    # No final newline: installer must not join the marker to this command.
    rcfile.write_text('export MY_USER_SETTING=1', encoding='utf-8')
    cmd = ['autocomplete', 'install', f'--shell={shell}']
    assert KwconfModal.main(argv=cmd) == 0
    content = rcfile.read_text(encoding='utf-8')
    assert content.startswith('export MY_USER_SETTING=1\n')
    assert content.count(setup._START) == 1
    assert setup._rc_block(hook) in content
    assert hook.is_file()
    # Shell scripts must use LF, including when written by Windows Python.
    assert b'\r\n' not in hook.read_bytes()
    assert b'\r\n' not in rcfile.read_bytes()
    assert KwconfModal.main(argv=cmd) == 0
    assert rcfile.read_text(encoding='utf-8') == content
    capsys.readouterr()
    assert KwconfModal.main(argv=['autocomplete', f'--shell={shell}']) == 0
    assert '(registered)' in capsys.readouterr().out


def test_install_protects_unmanaged_files(shell_home, monkeypatch):
    monkeypatch.setattr(
        setup, '_shellcode', lambda shell: '# fake shell code\n'
    )
    hook, rcfile = setup._paths('bash')
    hook.parent.mkdir(parents=True)
    hook.write_text('custom code', encoding='utf-8')
    with pytest.raises(RuntimeError, match='unmanaged file'):
        setup._install_shell_hook('bash')
    assert hook.read_text(encoding='utf-8') == 'custom code'
    assert not rcfile.exists()

    hook.unlink()
    rcfile.write_text(setup._START + '\n', encoding='utf-8')
    with pytest.raises(RuntimeError, match='Malformed'):
        setup._install_shell_hook('bash')
    assert not hook.exists()


@pytest.mark.parametrize('uv', [None, '/fake/uv'])
def test_install_missing_backend_targets_current_venv(monkeypatch, uv):
    states = iter([False, True])
    monkeypatch.setattr(setup, '_backend_available', lambda: next(states))
    monkeypatch.setattr(sys, 'prefix', '/fake/venv')
    monkeypatch.setattr(sys, 'base_prefix', '/fake/base')
    monkeypatch.setattr(shutil, 'which', lambda executable: uv)
    commands = []

    def run(command, *, check):
        assert check
        commands.append(command)

    monkeypatch.setattr(subprocess, 'run', run)
    setup._install_backend()
    expected = (
        [uv, 'pip', 'install', '--python', sys.executable]
        if uv
        else [sys.executable, '-m', 'pip', 'install']
    )
    assert commands[0][:-1] == expected
    assert commands[0][-1].startswith('argcomplete>=')


def test_install_does_not_modify_system_python(monkeypatch):
    monkeypatch.setattr(setup, '_backend_available', lambda: False)
    monkeypatch.setattr(sys, 'prefix', sys.base_prefix)
    with pytest.raises(RuntimeError, match='non-virtual Python'):
        setup._install_backend()


def test_real_shellcode_registers_global_bash_completion(
    shell_home, capsys, monkeypatch
):
    pytest.importorskip('argcomplete')
    bash = shutil.which('bash')
    if bash is None:
        pytest.skip('bash unavailable')
    # Noninteractive Bash can source BASH_ENV even with --noprofile/--norc.
    monkeypatch.delenv('BASH_ENV', raising=False)
    monkeypatch.delenv('ZSH_VERSION', raising=False)
    command = [bash, '--noprofile', '--norc', '-s']
    probe = subprocess.run(
        command,
        input=b'complete -D -F probe && complete -p -D\n',
        capture_output=True,
    )
    if probe.returncode:
        pytest.skip('bash does not support global completion (requires 4.2+)')
    assert KwconfModal.main(argv=['autocomplete', 'shellcode']) == 0
    code = capsys.readouterr().out
    # Pass shell code as LF-terminated bytes over stdin. In particular,
    # avoid Windows CRT/MSYS quoting of the multiline -c argument and
    # subprocess text-mode newline conversion on Windows.
    proc = subprocess.run(
        command,
        input=(code + '\ncomplete -p -D\n').encode('utf-8'),
        capture_output=True,
    )
    assert proc.returncode == 0, proc.stderr.decode(errors='replace')
    assert b'_python_argcomplete_global' in proc.stdout
    assert not list(shell_home.iterdir())
