#!/usr/bin/env python3
"""Hook PermissionRequest do Claude Code: deixa o Mapa de agentes responder os pedidos de permissao de
sessoes do terminal e do VS Code. Opcional: so e instalado com `install.sh --approvals`.

Grava ~/.claude/state/pedidos/<id>.json com o pedido e espera <id>.decisao, que o servidor do mapa grava
quando voce clica em Permitir ou Negar. O dialogo no terminal continua valendo ao mesmo tempo: quem
responder primeiro vence.

O Claude Code nao encerra o hook quando o terminal responde. O sinal e o registro da sessao em
~/.claude/sessions/<pid>.json: `status` fica "waiting" enquanto o dialogo esta aberto e muda quando ele
e respondido. O hook sai entao, ou se a sessao fechar, ou no PRAZO, e sempre apaga o pedido.
Sessoes --bg ficam de fora: o chat do mapa ja responde por elas.
Nunca falha: hook com erro atrapalha a sessao. So biblioteca padrao.
"""

import glob
import json
import os
import re
import secrets
import signal
import sys
import tempfile
import time

BASE = os.path.expanduser('~/.claude')
PASTA = os.path.join(BASE, 'state', 'pedidos')
ID_SESSAO = re.compile(r'^[0-9A-Za-z_-]{1,80}$')
PRAZO = 590  # o timeout do hook no settings.json e 600 s
INTERVALO = 0.4
ESPERA_WAITING = 5  # o status pode demorar um instante a virar "waiting"
MAX_RESUMO = 2000


def registro(sid):
    """(caminho, registro) da sessao em ~/.claude/sessions, ou (None, None)."""
    for caminho in glob.glob(os.path.join(BASE, 'sessions', '*.json')):
        reg = ler_json(caminho)
        if isinstance(reg, dict) and reg.get('sessionId') == sid:
            return caminho, reg
    return None, None


def ler_json(caminho):
    try:
        with open(caminho) as arq:
            return json.load(arq)
    except (OSError, ValueError):
        return None


def processo_vivo(pid, proc_start):
    """Mesmo teste do painel: PID e instante de inicio (campo 22 do stat), para PID reaproveitado nao contar."""
    try:
        with open('/proc/%d/stat' % int(pid)) as arq:
            campos = arq.read().rsplit(')', 1)[1].split()
    except (OSError, ValueError, IndexError, TypeError):
        return False
    return proc_start is None or (len(campos) > 19 and campos[19] == str(proc_start))


def inicio_do_processo(pid):
    try:
        with open('/proc/%d/stat' % pid) as arq:
            return arq.read().rsplit(')', 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def resumo(entrada):
    """O que a ferramenta vai fazer, em uma linha: comando, arquivo, URL... ou o input inteiro."""
    if not isinstance(entrada, dict):
        return ''
    for chave in ('command', 'file_path', 'notebook_path', 'url', 'pattern', 'path', 'query', 'prompt'):
        valor = entrada.get(chave)
        if isinstance(valor, str) and valor.strip():
            return valor[:MAX_RESUMO]
    return json.dumps(entrada, ensure_ascii=False)[:MAX_RESUMO]


def gravar(caminho, dados):
    fd, tmp = tempfile.mkstemp(dir=PASTA, suffix='.tmp')
    with os.fdopen(fd, 'w') as arq:
        json.dump(dados, arq)
    os.replace(tmp, caminho)


def main():
    dados = json.load(sys.stdin)
    sid = str(dados.get('session_id') or '')
    if not ID_SESSAO.match(sid):
        return
    arq_reg, reg = registro(sid)
    if reg is None or reg.get('kind') in ('bg', 'background'):
        return
    os.makedirs(PASTA, mode=0o700, exist_ok=True)
    pid = secrets.token_hex(8)
    pedido = os.path.join(PASTA, pid + '.json')
    decisao = os.path.join(PASTA, pid + '.decisao')
    entrada = dados.get('tool_input')

    def limpar(*_):
        for c in (pedido, decisao):
            try:
                os.remove(c)
            except OSError:
                pass
        if _:  # chamado pelo sinal
            sys.exit(0)

    signal.signal(signal.SIGTERM, limpar)
    signal.signal(signal.SIGHUP, limpar)
    try:
        gravar(pedido, {
            'id': pid, 'sessao': sid, 'ts': time.time(), 'ferramenta': str(dados.get('tool_name') or ''),
            'resumo': resumo(entrada),
            'descricao': str((entrada or {}).get('description') or '')[:300] if isinstance(entrada, dict) else '',
            'pid': os.getpid(), 'procStart': inicio_do_processo(os.getpid()),
        })
        inicio, viu_waiting = time.time(), False
        while time.time() - inicio < PRAZO:
            escolha = ler_json(decisao)
            if isinstance(escolha, dict) and escolha.get('decisao') in ('allow', 'deny'):
                saida = {'behavior': escolha['decisao']}
                if escolha['decisao'] == 'deny':
                    saida['message'] = 'Denied from Agent Map'
                print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PermissionRequest', 'decision': saida}}))
                return
            reg = ler_json(arq_reg)
            if not isinstance(reg, dict) or not processo_vivo(reg.get('pid'), reg.get('procStart')):
                return  # sessao fechou
            if reg.get('status') == 'waiting':
                viu_waiting = True
            elif viu_waiting or time.time() - inicio > ESPERA_WAITING:
                return  # respondido no terminal (ou o dialogo nunca abriu)
            time.sleep(INTERVALO)
    finally:
        limpar()


if __name__ == '__main__':
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
