# Spec: Agente singleton com isolamento de `BrowserContext` por request

Status: proposto (ainda não implementado)
Escopo: `guitest/tools/browser/`

## 1. Problema

Hoje `BrowserSession` (`guitest/tools/browser/session.py`) mistura dois ciclos
de vida num único objeto:

- o processo do Playwright (`Playwright`, `Browser`) — caro de criar, deveria
  existir uma vez por processo da aplicação;
- o estado de um caso de teste (`BrowserContext`, `Page`, buffers de
  `console`/`network`/`dialogs`, `step_index`, `case_id`, `_last_snapshot`,
  `_dialog_policy`) — mutável, deveria existir uma vez por request.

`new_test_context()` reforça essa mistura: ela **fecha** o contexto anterior
(`if self.context: await self.context.close()`) e zera os buffers da própria
instância. Se essa mesma `BrowserSession` for compartilhada entre requests
concorrentes (necessário porque o agente/tools devem ser singleton), a
segunda request destrói o contexto e os dados da primeira.

As tools (`observation.py`, `navigation.py`, `interaction.py`,
`assertions.py`) são construídas hoje via `make_*_tools(s)`, fechando sobre
uma `BrowserSession` concreta passada em tempo de fábrica — ou seja, o
binding tool→sessão acontece uma vez, no startup, e não pode mudar por
request sem reconstruir as tools (e o agente) a cada request.

## 2. Objetivo

- Um único `Browser` do Playwright por processo.
- Um `BrowserContext` (+ `Page` + buffers) isolado por request, sem
  compartilhamento nem interferência entre requests concorrentes.
- Um único objeto de agente (DeepAgents/LangGraph) e uma única lista de
  `BaseTool`, construídos uma vez no startup — nunca recriados por request.
- Nenhuma mudança de assinatura ou de comportamento nas tools existentes
  (`browser_click`, `assert_visible`, etc.) — elas continuam escrevendo
  `s.page`, `s.act(...)`, `s.locator(...)`.

## 3. Validação da premissa de concorrência

Investigado antes de desenhar a solução: como o DeepAgents (via
`create_agent`/`ToolNode` do LangGraph) efetivamente executa tool calls.

- **`ToolNode._afunc`** (`langgraph/prebuilt/tool_node.py`) despacha as tool
  calls de um mesmo turno assim:

  ```python
  coros = [self._arun_one(call, input_type, rt) for call, rt in zip(...)]
  outputs = await asyncio.gather(*coros)
  ```

  `asyncio.gather` chama `ensure_future` em cada corrotina, criando um
  `asyncio.Task` por tool call. Todo `Task` novo copia
  (`contextvars.copy_context()`) o contexto do ponto onde foi agendado.

- **`astream_events`** (`langchain_core/tracers/event_stream.py`,
  `_astream_events_implementation_v2`) roda a invocação real assim:

  ```python
  task = asyncio.create_task(consume_astream())
  ...
  finally:
      task.cancel()
      with contextlib.suppress(asyncio.CancelledError):
          await task
  ```

  Mesma garantia: a task criada é filha da task chamadora e herda seu
  contexto no momento da criação.

**Conclusão**: um `contextvars.ContextVar` setado antes de chamar
`agent.ainvoke(...)` ou `agent.astream_events(...)` está disponível,
corretamente isolado por request, em toda a árvore de tasks que a execução
do grafo gera — incluindo tool calls paralelas e subagents (que são
disparados como tool calls comuns). Isso vale tanto para `ainvoke` quanto
para `astream_events`; ambos passam por `asyncio.Task`, nunca por thread ou
processo separado.

**Limite conhecido (fora do escopo desta spec)**: se a execução for
retomada em uma request/processo diferente daquele que a iniciou — resume de
`interrupt()` via checkpointer, LangGraph Platform com fila/worker — a nova
request roda em uma árvore de tasks sem ancestralidade com a antiga, então o
`ContextVar` não atravessa essa fronteira. Nesse cenário seria necessário
re-`set()` o `ContextVar` no início da retomada, resolvendo a sessão pelo
`thread_id`/`case_id` do state do grafo. O fluxo síncrono padrão (uma
request = uma chamada a `ainvoke`/`astream_events` do início ao fim) não é
afetado.

## 4. Arquitetura proposta

```
                    ┌─────────────────────────────┐
  startup do app    │        BrowserManager        │  singleton, 1x
  ───────────────►  │  Playwright + Browser         │
                     └──────────────┬───────────────┘
                                    │ new_session(case_id, storage_state)
                                    │  (por request)
                                    ▼
                     ┌───────────────────────────────┐
                     │         BrowserSession          │  1 por request
                     │  BrowserContext + Page + buffers │
                     └──────────────┬───────────────────┘
                                    │ session_scope(session): ContextVar.set()
                                    ▼
   agente singleton  ┌───────────────────────────────┐
   (tools também      │   agent.ainvoke / astream_...  │
   singleton, criadas │   ToolNode → asyncio.gather     │
   1x no startup)     │   cada tool call: s = proxy →   │
                       │   ContextVar.get() = a sessão   │
                       │   desta request                 │
                       └───────────────────────────────┘
```

### 4.1 `BrowserManager` (novo, em `session.py` ou `manager.py`)

Substitui a parte de `BrowserSession.start()`/`close()` que lida com
`Playwright`/`Browser`. Responsabilidades:

- `async def start(self, *, headless: bool = True) -> None` — abre
  `async_playwright()` e faz `chromium.launch(...)` uma vez.
- `async def close(self) -> None` — fecha `Browser` e para o Playwright
  (chamado só no shutdown do app, nunca por request).
- `async def new_session(self, run_dir, case_id, *, base_url=None,
  storage_state=None, **session_cfg) -> BrowserSession` — cria um
  `BrowserContext` novo a partir do `Browser` singleton e devolve uma
  `BrowserSession` fresca (ver 4.2) já com `context`/`page` prontos. Não
  toca em nenhum estado de outra sessão.

Um único `Browser` suporta múltiplos `BrowserContext`s concorrentes sem
interferência de cookies/localStorage/rede entre eles — é o mecanismo nativo
de isolamento do Playwright, mais barato que subir um `Browser` por request.

### 4.2 `BrowserSession` (refatorado)

Fica só com o que hoje é por-caso-de-teste: `context`, `_page`, `case_id`,
`step_index`, os buffers (`console`, `page_errors`, `network`, `dialogs`),
`_last_snapshot`, `_dialog_policy`, e todos os métodos que já existem hoje
(`act`, `snapshot`, `snapshot_diff`, `locator`, `_resolve`, `_console_errors`,
`_failed_requests`, `save_storage_state`, `start_trace`/`stop_trace`,
`screenshot`, `dump_evidence`).

Muda:
- Remove `start()` e a criação de `Playwright`/`Browser` — recebe o
  `BrowserContext` já pronto (criado pelo `BrowserManager`) no construtor
  (ou via `classmethod create(...)`).
- `close()` agora fecha só `self.context` (não mexe em `Browser`/`Playwright`).
- `new_test_context()` deixa de existir como "trocar de contexto na mesma
  instância" — vira a fábrica `BrowserManager.new_session(...)`, que sempre
  devolve uma instância nova. Uma `BrowserSession` passa a representar
  exatamente um caso de teste, do início ao fim, nunca é reciclada.

Sem mudanças de assinatura em `act`, `snapshot`, `locator`, etc. — quem
consome via `s.<algo>` não percebe a refatoração.

### 4.3 `context.py` (novo)

```python
import contextvars
from contextlib import asynccontextmanager

from .session import BrowserSession

current_session: contextvars.ContextVar[BrowserSession] = contextvars.ContextVar(
    "guitest_current_browser_session"
)


class NoActiveBrowserSession(RuntimeError):
    """Uma tool foi chamada fora de um session_scope() ativo."""


class _SessionProxy:
    """Repassa todo acesso de atributo para a BrowserSession da request
    atual, resolvida em tempo de chamada via ContextVar — nunca em tempo de
    construção. Permite que as tools sejam objetos singleton."""

    def __getattr__(self, name):
        try:
            session = current_session.get()
        except LookupError as exc:
            raise NoActiveBrowserSession(
                "nenhuma BrowserSession ativa nesta task; chame dentro de "
                "session_scope()"
            ) from exc
        return getattr(session, name)


current_session_proxy = _SessionProxy()


@asynccontextmanager
async def session_scope(session: BrowserSession):
    """Ativa `session` como a BrowserSession corrente para esta task (e para
    toda task filha criada a partir daqui — inclusive as tool calls que o
    ToolNode despachar via asyncio.gather/create_task). Ao sair, desfaz o
    bind e fecha o BrowserContext da request."""
    token = current_session.set(session)
    try:
        yield session
    finally:
        current_session.reset(token)
        await session.close()
```

### 4.4 `factory.py` (ajustado)

`make_browser_tools()` passa a aceitar `session` **opcional**:

- Omitido (caso normal, agente singleton): as tools fecham sobre
  `current_session_proxy` — construídas uma vez no startup, sem depender de
  nenhuma request específica.
- Informado explicitamente: comportamento atual preservado, útil para
  scripts standalone/testes que não passam por `session_scope`.

```python
def make_browser_tools(
    session: BrowserSession | _SessionProxy | None = None,
    *,
    include_assertions: bool = True,
    include_session_control: bool = True,
) -> list[BaseTool]:
    s = session if session is not None else current_session_proxy
    ...  # resto igual
```

`make_observation_tools`, `make_navigation_tools`, `make_interaction_tools`,
`make_assertion_tools`, `make_session_tools` **não mudam** — continuam
recebendo `s` e usando `s.<atributo>`; não sabem (nem precisam saber) se `s`
é uma `BrowserSession` de verdade ou o proxy.

`build_session(...)` (a função standalone atual) fica para uso fora do
padrão singleton (scripts, testes locais); a doc da função passa a deixar
isso explícito.

### 4.5 Bootstrap da aplicação (exemplo, não é código de lib)

```python
manager = BrowserManager()
await manager.start(headless=True)

browser_tools = make_browser_tools()          # 1x, sem session
agent = create_deep_agent(subagents=[{
    "name": "test-executor",
    "tools": browser_tools,
    ...
}])                                            # 1x

# por request:
async def handle_request(case_id: str, run_dir: Path, user_input: str):
    session = await manager.new_session(run_dir, case_id)
    async with session_scope(session):
        return await agent.ainvoke({"messages": [...]})
    # __aexit__ do session_scope já fechou o BrowserContext aqui
```

Cada `handle_request` roda em sua própria asyncio Task (garantido pelo
framework web — FastAPI, um `asyncio.create_task` por conexão, etc.); é essa
Task que ancora o `ContextVar` para toda a subárvore de tool calls daquela
request, conforme validado na seção 3.

## 5. Casos de borda já cobertos sem mudança extra

- **`_on_dialog`** (`page.on("dialog", ...)`) usa `asyncio.ensure_future` para
  chamar `dialog.accept()/dismiss()`, mas isso é um *bound method* da
  instância `BrowserSession` daquela request (`page.on` foi registrado com
  `self._wire_page` daquela sessão específica) — não passa pelo proxy nem
  pelo `ContextVar`. Correto por construção: o callback já "sabe" a que
  sessão pertence porque foi registrado nela.
- **Cancelamento de request no meio do stream** (`astream_events` cancelando
  sua task interna se o consumidor parar de iterar): o fechamento do
  `BrowserContext` não pode depender do fim "normal" do generator — por isso
  `session_scope` fecha no `finally` do próprio `async with` do handler, não
  dentro do loop de consumo de eventos.

## 6. Arquivos afetados

| Arquivo | Mudança |
|---|---|
| `guitest/tools/browser/session.py` | split em `BrowserManager` (novo) + `BrowserSession` (reduzido ao escopo de 1 caso de teste) |
| `guitest/tools/browser/context.py` | novo — `ContextVar`, `_SessionProxy`, `session_scope`, `NoActiveBrowserSession` |
| `guitest/tools/browser/factory.py` | `make_browser_tools`/`build_session` passam a suportar sessão implícita via proxy |
| `guitest/tools/browser/__init__.py` | exporta `BrowserManager`, `session_scope`, `current_session_proxy`, `NoActiveBrowserSession` |
| `guitest/tools/browser/observation.py`, `navigation.py`, `interaction.py`, `assertions.py` | **sem alteração** |
| `guitest/tools/browser/types.py`, `js_snapshot.py`, `snapshot.py` | **sem alteração** |

## 7. Plano de testes

- Unit: duas `BrowserSession` simultâneas (via `BrowserManager.new_session`
  duas vezes) não compartilham `context`/buffers; fechar uma não afeta a
  outra.
- Unit: `_SessionProxy` levanta `NoActiveBrowserSession` fora de
  `session_scope`, e resolve para a sessão certa dentro dele.
- Concorrência: duas `session_scope` + duas chamadas de tools "paralelas"
  (via `asyncio.gather` no teste) cada uma vendo sua própria sessão —
  reproduz em miniatura o que o `ToolNode` faz de verdade.
- Regressão: `make_browser_tools(session_concreta)` (modo explícito) continua
  funcionando idêntico ao comportamento atual, para não quebrar scripts
  existentes.

## 8. Fora de escopo

- Resume de `interrupt()`/checkpointer entre processos (ver limite descrito
  na seção 3) — requer um mecanismo próprio de re-bind do `ContextVar` por
  `thread_id`, a ser especificado separadamente se/quando o projeto adotar
  human-in-the-loop.
- Framework web específico (FastAPI, etc.) — a seção 4.5 é ilustrativa, a
  integração real fica a critério de quem hospeda o agente.
