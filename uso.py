"""Uso do plano (janelas de 5h e 7d), de duas fontes locais:

- ~/.claude.json, bloco `cachedUsageUtilization`: o proprio Claude Code guarda ali o uso que ele busca na conta,
  em qualquer tipo de sessao (terminal, VS Code, --bg). Traz tambem o nome do plano (`oauthAccount.planDisplayName`).
- ~/.claude/state/uso-plano.json: gravado pelo statusLine (hooks/status-uso.py), que so roda em sessao
  interativa de terminal.

Vale a fonte mais recente. Planos sem a janela de 5 horas (Ultra) nao mostram essa janela, mesmo que o
arquivo do statusLine ainda tenha um valor antigo dela. Aqui so se le e se calcula o que a tela mostra;
nada do ~/.claude.json alem do uso e do nome do plano sai daqui. So biblioteca padrao.
"""

import json
import os
import time
from datetime import datetime

ARQUIVO = os.path.expanduser('~/.claude/state/uso-plano.json')
CACHE_CLAUDE = os.path.expanduser('~/.claude.json')
JANELAS = ('five_hour', 'seven_day', 'spend_limit')
PLANOS_SEM_5H = {'ultra'}
VELHO_SEGUNDOS = 30 * 60

_cache = {}  # caminho -> (mtime, resultado): o ~/.claude.json tem centenas de KB


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _epoch(iso):
    if not isinstance(iso, str):
        return None
    try:
        return datetime.fromisoformat(iso.replace('Z', '+00:00')).timestamp()
    except ValueError:
        return None


def ler(caminho=ARQUIVO):
    try:
        with open(caminho) as arq:
            dados = json.load(arq)
    except (OSError, ValueError):
        return None
    return dados if isinstance(dados, dict) else None


def ler_cache_claude(caminho=CACHE_CLAUDE):
    """Uso do `cachedUsageUtilization` no formato do arquivo do statusLine, mais `plano` e `sem5h`, ou None."""
    try:
        mtime = os.stat(caminho).st_mtime
    except OSError:
        return None
    guardado = _cache.get(caminho)
    if guardado and guardado[0] == mtime:
        return guardado[1]
    dados = ler(caminho) or {}
    bloco = dados.get('cachedUsageUtilization')
    conta = dados.get('oauthAccount')
    plano = conta.get('planDisplayName') if isinstance(conta, dict) else None
    saida = None
    if isinstance(bloco, dict) and isinstance(bloco.get('utilization'), dict):
        util = bloco['utilization']
        saida = {'plano': plano if isinstance(plano, str) else None,
                 # a conta responde five_hour: null quando o plano nao tem essa janela
                 'sem5h': 'five_hour' in util and util['five_hour'] is None}
        for nome in ('five_hour', 'seven_day'):
            j = util.get(nome)
            if isinstance(j, dict) and _num(j.get('utilization')) is not None:
                janela = {'used_percentage': j['utilization']}
                reset = _epoch(j.get('resets_at'))
                if reset is not None:
                    janela['resets_at'] = reset
                saida[nome] = janela
        buscado = _num(bloco.get('fetchedAtMs'))
        saida['atualizadoEm'] = buscado / 1000 if buscado else mtime
    _cache[caminho] = (mtime, saida)
    return saida


def ler_tudo(arquivo=ARQUIVO, cache_claude=CACHE_CLAUDE):
    """Junta as duas fontes: as janelas da mais recente e o plano do Claude Code."""
    status = ler(arquivo)
    claude = ler_cache_claude(cache_claude)
    if not claude:
        return status
    mais_novo_status = status and (_num(status.get('atualizadoEm')) or 0) > (claude.get('atualizadoEm') or 0)
    dados = dict(status) if mais_novo_status else {k: v for k, v in claude.items() if k not in ('plano', 'sem5h')}
    dados['plano'] = claude.get('plano')
    if claude.get('sem5h') or (claude.get('plano') or '').strip().lower() in PLANOS_SEM_5H:
        dados.pop('five_hour', None)
    return dados


def calcular(dados, agora=None):
    """Estado para a tela. Janela com resets_at no passado conta como zerada (0%, sem reset)."""
    agora = agora or time.time()
    if not dados:
        return {'disponivel': False}
    saida = {'disponivel': True, 'sessao': dados.get('sessao')}
    if isinstance(dados.get('plano'), str):
        saida['plano'] = dados['plano']
    for nome in JANELAS:
        j = dados.get(nome)
        if not isinstance(j, dict) or _num(j.get('used_percentage')) is None:
            continue
        reset = _num(j.get('resets_at'))
        zerada = reset is not None and reset <= agora
        item = {k: v for k, v in j.items() if k in ('used_usd', 'limit_usd', 'period')}
        item['usado'] = 0.0 if zerada else float(j['used_percentage'])
        item['resetsEm'] = None if (zerada or reset is None) else int(reset - agora)
        item['zerada'] = zerada
        saida[nome] = item
    atualizado = _num(dados.get('atualizadoEm'))
    saida['atualizadoEm'] = atualizado
    saida['idade'] = None if atualizado is None else max(0, int(agora - atualizado))
    saida['velho'] = saida['idade'] is None or saida['idade'] > VELHO_SEGUNDOS
    saida['disponivel'] = any(n in saida for n in JANELAS)
    return saida
