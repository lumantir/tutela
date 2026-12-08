<h1 align="center">Tutela</h1>
<p align="center"><b>A IA pode usar o seu navegador. Sob tutela.</b><br>As suas regras entre um agente de IA e o seu Chrome, da Lumantir.</p>
<p align="center"><a href="README.md">Read in English</a> · <a href="MANIFESTO.pt.md">Manifesto</a> · <a href="bench/results.md">Teste ao vivo</a></p>

---

Deixar um agente de IA usar o seu navegador é deixar que ele use tudo em que você está logado: seu e-mail, seu banco,
os sistemas da sua empresa. A Tutela faz você escrever aonde ele pode ir, e confere isso a cada clique.

Ela fica entre qualquer cliente MCP (Claude Code, Claude Desktop, Cursor, Codex, DeepSeek Harness, o seu próprio
agente) e o [servidor Chrome DevTools MCP](https://github.com/ChromeDevTools/chrome-devtools-mcp) do Google, que
controla o seu Chrome de verdade. Não muda nenhum dos dois. Sites bloqueados nunca são abertos, lidos ou tocados. Sites
onde as ações importam esperam o seu sim. Rodar código numa página ou enviar arquivos do seu disco sempre pergunta
antes. Toda ação vai para um diário encadeado por hash. Sem resposta, é não.

Roda na sua máquina, como um pequeno processo Python, sem dependências no Python 3.11+. Nada é enviado a lugar nenhum.

```
pip install tutela
tutela init        # cria ~/.tutela/rules.toml
tutela check       # as suas regras, em palavras
```

## Regras em uma dúzia de linhas

```toml
[sites]
allow = ["github.com", "wikipedia.org"]          # uso livre
deny  = ["meubanco.com.br", "mail.google.com"]   # nunca abrir, ler ou tocar
ask   = ["linkedin.com"]                         # todo clique, digitação ou envio espera o seu sim
unknown = "ask"                                  # qualquer outro site: pergunta na primeira vez ("allow" | "deny")

[tools]
ask  = ["evaluate_script", "upload_file", "set_logpoints", "emulate", "take_heapsnapshot", "screencast_start"]
deny = []                                        # ferramentas que o agente nem vê
ask_on_file_write = true                         # salvar capturas ou rastros no seu disco pergunta antes

[confirm]
timeout = 120                                    # segundos; silêncio é não
```

Um domínio cobre os seus subdomínios. Sites parecidos não passam: `evilgithub.com`, `github.com.evil.io` e
`https://github.com@evil.io/` não são `github.com`. Endereços `javascript:` e `data:` são recusados, e páginas
`chrome://` ou `file://` sempre perguntam.

## Conectar

Ative a depuração remota uma vez no Chrome 144 ou mais novo: abra `chrome://inspect/#remote-debugging`. É preciso ter
o Node.js: a Tutela inicia `npx chrome-devtools-mcp@latest --autoConnect` para você, com estatísticas de uso e
verificação de atualizações desligadas.

| Cliente | Como |
|---|---|
| Claude Code | `claude mcp add browser -- tutela run` |
| Claude Desktop | [`examples/claude_desktop_config.json`](examples/claude_desktop_config.json) |
| Cursor | [`examples/cursor-mcp.json`](examples/cursor-mcp.json) em `~/.cursor/mcp.json` |
| Codex | [`examples/codex-config.toml`](examples/codex-config.toml) em `~/.codex/config.toml` |
| DeepSeek Harness | **Plugins** > **Add plugin** > a pasta [`integrations/deepseek-harness`](integrations/deepseek-harness) |
| Qualquer outro | comando `tutela`, argumentos `run` |

Para proteger outro comando, coloque-o depois de `--`: `tutela run -- npx -y chrome-devtools-mcp@latest --browserUrl=http://127.0.0.1:9222`.

## O que ela faz

| | O que a Tutela faz |
|---|---|
| **Onde** | Antes de toda chamada que mexe numa página, pergunta ao navegador em que site ela está. Sites bloqueados são recusados, inclusive para leitura. |
| **Onde a página foi parar** | Depois de toda ação que pode mudar a página (um clique, uma tecla, uma navegação), confere de novo. Se a página caiu num site bloqueado, a resposta do navegador é retida e o agente é orientado a sair. |
| **O que precisa de uma pessoa** | Sites em `ask`, sites fora de qualquer lista, rodar código, enviar arquivos e gravar no disco mostram exatamente o que vai acontecer e esperam. |
| **Como pergunta** | Dentro do seu cliente de IA, se ele suporta elicitation do MCP; senão, uma pequena janela na sua tela; senão, a resposta é não. |
| **O que fica** | `~/.tutela/journal.jsonl`: uma linha por ação, cada uma com o hash da anterior (`tutela log`, `tutela verify`). O que o agente digitou fica como impressão digital, nunca como texto. |

O agente fica sabendo por que foi parado, e é orientado a não contornar. A regra mora fora do modelo, onde nenhuma
página consegue discutir com ela.

## Deixe trabalhar sozinha

Perguntar toda hora cansa. O `[autonomy]` nas regras deixa você dizer sim **uma vez**:

```toml
[autonomy]
level = "session"      # "ask" (padrão) · "session": um sim, e ela trabalha sozinha · "free": nenhuma pergunta
minutes = 0            # encerra a autorização da sessão depois de tantos minutos (0 = quando a sessão acabar)
keep_asking = []       # ferramentas que continuam perguntando mesmo assim, ex.: ["upload_file"]
internal_pages = false # páginas chrome:// e file:// continuam perguntando, a menos que seja true
```

Ou por execução, sem mexer no arquivo: `tutela run --autonomy session`.

Com `session`, na primeira vez que algo precisar de você a Tutela faz **uma** pergunta ampla: o que a IA pode fazer
sozinha, o que continua bloqueado, o que ainda pergunta. Se você disser sim, ela para de perguntar até a sessão acabar.
Se disser não, volta a perguntar de cada ação. Com `free` não há pergunta nenhuma. Nos dois casos:

- **Sites bloqueados continuam bloqueados.** São recusados, nunca perguntados. Um clique que cai num deles continua
  tendo o conteúdo retido.
- **Páginas internas do Chrome e arquivos locais continuam perguntando** (`chrome://settings/passwords`,
  `file:///...`), assim como uma página que a Tutela não consegue identificar, porque ela poderia ser um site
  bloqueado. Ligue a primeira com `internal_pages = true`.
- **Tudo vai para o diário**, como `granted`, para você ver depois o que ela fez sozinha.
- **`tutela stop` tira tudo de volta na hora.** A IA volta a perguntar, e a autorização de `session` precisa ser dada
  de novo.

A pergunta avisa com todas as letras quando **nenhum site está bloqueado**: a autorização da sessão alcança então
tudo em que você está logado, como o banco e o e-mail. Coloque esses em `sites.deny` antes de dizer sim.

## O teste ao vivo

[`bench/live_chrome.py`](bench/live_chrome.py) controla um Chrome de verdade pelo servidor Chrome DevTools MCP de
verdade, com a Tutela no meio, e responde ele mesmo às perguntas da Tutela. Primeira rodada, no Windows, Chrome 158:

| Ação | Regra | Resultado |
|---|---|---|
| Abrir `example.com` | permitido | abriu |
| Clicar no link para `iana.org`, pedindo o conteúdo da página nova | `iana.org` bloqueado | conteúdo **retido**, agente orientado a sair |
| Ler a página que agora está em `iana.org` | bloqueado | **recusado** |
| Voltar | sair é permitido | feito |
| Abrir `github.com/lumantir` | bloqueado | **recusado**, nem chegou ao navegador |
| Rodar `document.cookie` numa página | sempre pergunta | a pessoa disse não: **recusado** |
| Abrir `rfc-editor.org` | fora de qualquer lista | a pessoa disse sim: abriu, e não perguntou de novo para esse site |
| `tutela verify` | | 14 entradas, corrente intacta |

Chamadas recusadas respondem em menos de 25 ms. As que passam custam uma consulta extra à lista de páginas, antes e
depois, algumas dezenas de milissegundos. Saída completa: [`bench/results.md`](bench/results.md).

Testes sem navegador (67, com um servidor falso que responde como o real): `python -m unittest discover -s tests`.

## O que ela não faz

- **Ela decide onde, não o quê.** Num site permitido, um clique ruim é permitido. Ponha em `ask` os sites onde as
  ações importam (e-mail, redes sociais, lojas, painéis) e em `deny` os que precisam ficar privados.
- **Ela não julga o que a página diz.** Uma página ainda pode enganar o agente dentro dos sites que você permitiu.
- **Ela não desfaz o carregamento de uma página.** Um clique, um redirecionamento ou voltar podem cair num site
  bloqueado. A página carrega no seu navegador antes de a Tutela ver: ela retém o que voltou e recusa todo o resto lá,
  mas o que a própria página fez ao carregar já aconteceu.
- **Ler é permitido em sites fora de qualquer lista.** Só `deny` impede que uma página seja lida.
- **Ela lê a lista de páginas que o servidor Chrome DevTools MCP imprime.** Se esse formato mudar, as páginas ficam sem
  identificação e toda ação nelas pergunta a uma pessoa: ela falha para o lado de perguntar, não de permitir.
- **Foi testada só com o servidor Chrome DevTools MCP,** via entrada e saída padrão.
- **O diário revela adulteração, mas não impede uma reescrita completa.** Copie de vez em quando o hash final
  (`tutela verify`) para outro lugar.
- **Perguntar exige um jeito de perguntar.** Sem elicitation no cliente e sem área de trabalho para a janela, toda
  pergunta é respondida com não.
- **Em autonomia, uma ação nociva num site permitido é permitida.** A autorização responde perguntas; não julga o que
  a IA faz nos sites que você deixou abertos. É o modo certo para sites em que você confia e uma lista `deny` enxuta,
  não para um navegador onde tudo está aberto e tudo está logado.

## Comandos

```
tutela run [--rules ARQUIVO] [--journal ARQUIVO] [--confirm auto|elicit|dialog|deny] [--autonomy ask|session|free] [-- <comando do servidor>]
tutela init [CAMINHO] [--force]  # regras iniciais
tutela check [--rules ARQUIVO]   # as regras, em palavras
tutela log [-n 20]               # últimas entradas do diário
tutela verify                    # confere a corrente de hashes
tutela stop                      # tira a autonomia agora: a IA volta a perguntar
```

As regras são lidas de `--rules`, depois `./tutela.toml`, depois `~/.tutela/rules.toml` (mude a pasta com
`TUTELA_HOME`), depois os padrões: nenhum site permitido ou bloqueado, todo site novo pergunta.

## Créditos

A Tutela protege o [servidor Chrome DevTools MCP](https://github.com/ChromeDevTools/chrome-devtools-mcp) do Google
(Apache-2.0), que ela inicia com `npx` e não inclui.

## Apoie

A Tutela é aberta e roda na sua própria máquina; nada nela depende de um servidor da Lumantir. Se ela é útil para
você, apoie o trabalho em https://lumantir.com/apoiar/

## Licença

MIT. Veja [LICENSE](LICENSE).

---

<p align="center">
<a href="https://lumantir.com">lumantir.com</a> · <a href="https://github.com/lumantir">github.com/lumantir</a> · <a href="mailto:contact@lumantir.com">contact@lumantir.com</a>
</p>
