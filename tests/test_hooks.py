"""Testes dos hooks (alerta e uso) e do registro deles no settings.json."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)
import configurar_claude as cc  # noqa: E402

PASTA = '/opt/mapa agentes'  # com espaco: os comandos precisam sair citados


class TestConfigurarClaude(unittest.TestCase):
    def test_settings_vazio(self):
        dados, _ = cc.instalar({}, PASTA)
        self.assertEqual(dados['statusLine']['command'], "python3 '/opt/mapa agentes/hooks/status-uso.py'")
        self.assertEqual(dados['hooks']['Notification'][0]['hooks'][0]['command'], "python3 '/opt/mapa agentes/hooks/notificacao-sessao.py'")

    def test_idempotente(self):
        uma, _ = cc.instalar({}, PASTA)
        duas, _ = cc.instalar(json.loads(json.dumps(uma)), PASTA)
        self.assertEqual(uma, duas)

    def test_statusline_existente_e_encadeado_e_volta_na_remocao(self):
        antes = {'statusLine': {'type': 'command', 'command': "bash ~/minha linha.sh 'x'", 'padding': 1},
                 'hooks': {'Notification': [{'hooks': [{'type': 'command', 'command': 'outro.sh'}]}], 'Stop': []}}
        dados, _ = cc.instalar(json.loads(json.dumps(antes)), PASTA)
        self.assertEqual(cc.original_encadeado(dados['statusLine']['command']), "bash ~/minha linha.sh 'x'")
        self.assertEqual(dados['statusLine']['padding'], 1)
        self.assertEqual(len(dados['hooks']['Notification']), 2)
        depois, _ = cc.remover(dados, PASTA)
        self.assertEqual(depois, antes)

    def test_remover_do_zero_limpa_tudo(self):
        dados, _ = cc.instalar({'model': 'x'}, PASTA)
        self.assertEqual(cc.remover(dados, PASTA)[0], {'model': 'x'})

    def test_alerta_ja_registrado_por_outro_caminho_nao_duplica(self):
        antes = {'hooks': {'Notification': [{'hooks': [{'type': 'command', 'command': '~/.claude/hooks/notificacao-sessao.sh'}]}]}}
        dados, _ = cc.instalar(antes, PASTA)
        self.assertEqual(len(dados['hooks']['Notification']), 1)

    def test_aprovacoes_so_com_a_opcao_e_saem_na_remocao(self):
        sem, _ = cc.instalar({}, PASTA)
        self.assertNotIn('PermissionRequest', sem['hooks'])
        com, _ = cc.instalar({}, PASTA, aprovacoes=True)
        h = com['hooks']['PermissionRequest'][0]['hooks'][0]
        self.assertEqual((h['command'], h['timeout']), ("python3 '/opt/mapa agentes/hooks/permissao-sessao.py'", 600))
        de_novo, _ = cc.instalar(json.loads(json.dumps(com)), PASTA, aprovacoes=True)
        self.assertEqual(de_novo, com)
        outro = {'hooks': {'PermissionRequest': [{'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': 'guard.sh'}]}]}}
        dados, _ = cc.instalar(json.loads(json.dumps(outro)), PASTA, aprovacoes=True)
        self.assertEqual(len(dados['hooks']['PermissionRequest']), 2)  # o de outra ferramenta continua
        self.assertEqual(cc.remover(dados, PASTA)[0]['hooks'], outro['hooks'])

    def test_grava_com_backup(self):
        pasta = tempfile.mkdtemp()
        arq = os.path.join(pasta, 'settings.json')
        with open(arq, 'w') as f:
            json.dump({'a': 1}, f)
        cc.gravar(arq, {'a': 2})
        cc.gravar(arq, {'a': 3})  # mesmo segundo: o primeiro backup (com o original) nao pode sumir
        with open(arq) as f:
            self.assertEqual(json.load(f), {'a': 3})
        backups = sorted(n for n in os.listdir(pasta) if n.startswith('settings.json.bak-mapa-agentes-'))
        self.assertEqual(len(backups), 2)
        with open(os.path.join(pasta, backups[0])) as f:
            self.assertEqual(json.load(f), {'a': 1})


class TestHookAlerta(unittest.TestCase):
    def rodar(self, entrada, home):
        # PATH so com o python: sem notify-send, nada aparece na tela durante os testes
        env = dict(os.environ, HOME=home, PATH=os.path.dirname(sys.executable))
        return subprocess.run([sys.executable, os.path.join(RAIZ, 'hooks', 'notificacao-sessao.py')], input=entrada,
                              capture_output=True, text=True, env=env, timeout=10)

    def test_grava_alerta_e_recusa_id_ruim(self):
        home = tempfile.mkdtemp()
        r = self.rodar(json.dumps({'session_id': 'abc-1', 'message': 'needs your permission', 'cwd': '/x'}), home)
        self.assertEqual(r.returncode, 0)
        with open(os.path.join(home, '.claude', 'state', 'atencao', 'abc-1.json')) as f:
            self.assertEqual(json.load(f)['tipo'], 'permission_prompt')
        self.assertEqual(self.rodar(json.dumps({'session_id': '../../x'}), home).returncode, 0)
        self.assertEqual(os.listdir(os.path.join(home, '.claude', 'state', 'atencao')), ['abc-1.json'])
        self.assertEqual(self.rodar('nao e json', home).returncode, 0)


class TestHookPermissao(unittest.TestCase):
    """O hook de verdade, num subprocesso com HOME temporaria. A "sessao" e este processo de teste
    (vivo enquanto o teste roda); o status do registro faz o papel do dialogo no terminal."""

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.sessoes = os.path.join(self.home, '.claude', 'sessions')
        self.pedidos = os.path.join(self.home, '.claude', 'state', 'pedidos')
        os.makedirs(self.sessoes)
        self.registro('waiting')

    def registro(self, status, kind='interactive'):
        with open(os.path.join(self.sessoes, '123.json'), 'w') as f:
            json.dump({'pid': os.getpid(), 'procStart': None, 'sessionId': 's-1', 'kind': kind, 'status': status}, f)

    def iniciar(self):
        env = dict(os.environ, HOME=self.home)
        p = subprocess.Popen([sys.executable, os.path.join(RAIZ, 'hooks', 'permissao-sessao.py')], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, text=True, env=env)
        p.stdin.write(json.dumps({'session_id': 's-1', 'hook_event_name': 'PermissionRequest', 'tool_name': 'Bash',
                                  'tool_input': {'command': 'npm test', 'description': 'Roda os testes'}}))
        p.stdin.close()
        self.addCleanup(lambda: p.poll() is None and p.kill())
        self.addCleanup(p.stdout.close)
        return p

    def saida(self, p):
        p.wait(timeout=5)
        return p.stdout.read()

    def esperar_pedido(self):
        limite = time.time() + 5
        while time.time() < limite:
            achados = [n for n in os.listdir(self.pedidos) if n.endswith('.json')] if os.path.isdir(self.pedidos) else []
            if achados:
                with open(os.path.join(self.pedidos, achados[0])) as f:
                    return json.load(f)
            time.sleep(0.05)
        self.fail('o hook nao gravou o pedido')

    def test_decisao_do_mapa_vira_a_resposta_do_hook(self):
        p = self.iniciar()
        pedido = self.esperar_pedido()
        self.assertEqual((pedido['ferramenta'], pedido['resumo'], pedido['descricao']), ('Bash', 'npm test', 'Roda os testes'))
        with open(os.path.join(self.pedidos, pedido['id'] + '.decisao'), 'w') as f:
            json.dump({'decisao': 'allow'}, f)
        self.assertEqual(json.loads(self.saida(p))['hookSpecificOutput']['decision'], {'behavior': 'allow'})
        self.assertEqual(os.listdir(self.pedidos), [])

    def test_resposta_no_terminal_encerra_o_hook_sem_decidir(self):
        p = self.iniciar()
        self.esperar_pedido()
        self.registro('busy')  # o terminal respondeu: o dialogo fechou
        self.assertEqual(self.saida(p), '')
        self.assertEqual(p.returncode, 0)
        self.assertEqual(os.listdir(self.pedidos), [])

    def test_sessao_background_ou_sem_registro_sai_na_hora(self):
        self.registro('waiting', kind='bg')
        self.assertEqual(self.saida(self.iniciar()), '')
        os.remove(os.path.join(self.sessoes, '123.json'))
        self.assertEqual(self.saida(self.iniciar()), '')
        self.assertFalse(os.path.isdir(self.pedidos))


if __name__ == '__main__':
    unittest.main()
