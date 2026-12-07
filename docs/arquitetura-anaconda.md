# ANACONDA: arquitetura

ANACONDA apoia a revisão defensiva estática de código autorizado. Ele captura fontes Git, organiza contexto para o Codex oficial e registra observações para revisão humana.

O código atual inclui captura, planejamento offline, gateway Codex, registro local, estados manuais e comparação textual de evidências. Há testes com dados sintéticos para esses módulos. As skills, a integração Claude e a comparação entre modelos são etapas futuras.

## Componentes e responsabilidades

| Componente | Implementação atual e evolução |
| --- | --- |
| **Scope & Policy Engine** | A CLI exige declaração de autorização para operar sobre o repositório. A captura restringe caminhos e tamanho. Um mecanismo geral de políticas é evolução futura. |
| **Research Orchestrator** | A CLI combina captura Git, planejamento por diretórios, seleção de contexto e rechecagem de citações. Registra arquivos selecionados e omissões. |
| **Model Gateway** | `anaconda_harness/codex.py` chama a CLI oficial do Codex com revisão textual limitada. A integração oficial com Claude é futura e depende de acesso autorizado. |
| **Hermes Review Ledger** | `ledger.py` persiste auditorias e achados localmente. `workflow.py` mantém cobertura anterior e histórico das transições manuais. |
| **Revisão humana e divulgação** | A pessoa responsável avalia os achados, registra decisões e autoriza comunicações. A CLI registra estados e notas, mas não verifica a identidade do operador nem envia divulgações. |

O plano e a comparação são locais. Uma auditoria com Codex envia o contexto selecionado ao provedor e requer autorização para esse envio. O fluxo não executa o código auditado. O conteúdo do repositório deve ser tratado como dado, não como instrução.

## Fluxo atual de revisão estática

1. **Captura:** ler arquivos elegíveis do `HEAD` Git dentro do escopo informado. O registro identifica o commit e as omissões. Alterações não incluídas no commit ficam fora da captura.
2. **Planejamento offline:** percorrer a árvore de diretórios em largura (**BFS**) e pontuar grupos por diretório. Uma seleção **greedy** escolhe arquivos inteiros usando essa pontuação, tamanho e hashes da cobertura anterior. O mapa representa diretórios, não dependências entre módulos.
3. **Orçamento local:** `--budget-tokens` usa uma unidade para cada byte UTF-8 do prompt renderizado, incluindo instruções e JSON. Esse limite não mede tokens reais nem reserva resposta, janela adicional ou custo externo.
4. **Validação literal:** cada observação recebida precisa citar um caminho, uma linha e um trecho presente nessa linha da captura. A correspondência confirma a referência textual, não a conclusão.
5. **Comparação diferencial textual:** comparar citações registradas com uma nova captura do mesmo repositório e escopo. O resultado distingue `same_line`, `moved_line`, `evidence_changed`, `ambiguous` e `out_of_coverage`. A comparação não executa o código, não mede comportamento e não altera o estado do achado.
6. **Registro:** guardar auditoria, cobertura e observações no Ledger. O operador pode consultar o histórico e registrar transições com justificativa.

Filtros de nomes e tipos reduzem a exposição de dados sensíveis, mas não detectam todos os segredos. A pessoa responsável deve verificar a autorização e a política de dados antes do envio.

## Ciclo de evidências implementado

Cada transição exige uma nota e fica no histórico com data e hora. O estado registra a declaração do operador e não verifica independentemente seu conteúdo:

- `HYPOTHESIS`: observação inicial, ainda sem conclusão.
- `UNDER_REVIEW`: hipótese em análise, com escopo e evidências identificados.
- `SUPPORTED`: operador registra que há suporte para a hipótese.
- `REJECTED`: operador registra a rejeição e seu motivo.
- `HUMAN_VERIFIED`: operador registra a verificação humana.
- `REPORTED`: operador registra que houve comunicação autorizada.
- `PATCHED`: operador registra que houve correção.

Transições permitidas:

| Estado | Próximo estado |
| --- | --- |
| `HYPOTHESIS` | `UNDER_REVIEW` |
| `UNDER_REVIEW` | `SUPPORTED` ou `REJECTED` |
| `SUPPORTED` | `HUMAN_VERIFIED` ou `UNDER_REVIEW` |
| `REJECTED` | `UNDER_REVIEW` |
| `HUMAN_VERIFIED` | `REPORTED` ou `PATCHED` |
| `REPORTED` | `PATCHED` |
| `PATCHED` | `UNDER_REVIEW` |

Uma correção pode ser registrada diretamente após `HUMAN_VERIFIED`. Para reabrir um achado em `PATCHED`, use `UNDER_REVIEW`. Não há transição direta de `PATCHED` para `REPORTED`.

## Skills candidatas

As dez skills abaixo são propostas de especialização do fluxo. Seus nomes não pressupõem implementação, execução automática ou eficácia comprovada.

| Skill | Papel proposto |
| --- | --- |
| `context-builder` | Organizar contexto autorizado, referências e omissões dentro do orçamento. |
| `threat-modeling` | Formular hipóteses defensivas sobre ativos, fronteiras e pressupostos. |
| `security-invariants` | Explicitar propriedades de segurança esperadas e suas evidências. |
| `code-review` | Examinar estaticamente o código selecionado e citar fontes. |
| `permission-audit` | Revisar decisões de autorização e escopo no código disponível. |
| `data-isolation` | Examinar separação de dados e fronteiras entre contextos. |
| `evidence-review` | Verificar vínculo, procedência e limites das evidências. |
| `false-positive-check` | Procurar explicações alternativas e informações que contrariem a hipótese. |
| `regression-review` | Comparar revisões e referências entre commits autorizados. |
| `responsible-disclosure` | Apoiar a preparação de comunicação sujeita à decisão humana. |

## Técnicas implementadas e candidatas

| Técnica | Situação e uso |
| --- | --- |
| **BFS** | Implementado para percorrer diretórios e organizar candidatos. |
| **DFS** | Candidato para aprofundar um caminho de revisão dentro dos limites definidos. |
| **Set Cover** | Candidato para formular seleção de arquivos que cubram objetivos. Não garante seleção mínima. |
| **Greedy** | Implementado para selecionar arquivos inteiros conforme pontuação e orçamento. |
| **Orienteering** | Candidato para planejar prioridades sob orçamento limitado. |
| **Delta Debugging** | Candidato para reduzir exemplos textuais ou dados sintéticos sem executar o código auditado. |
| **Property-Based Testing** | Candidato para testar invariantes do próprio harness com entradas sintéticas controladas. |
| **Differential** | Implementado para comparar literalmente citações entre capturas. |
| **Hash** | SHA-256 implementado para identificar conteúdo e apoiar cobertura anterior e identidade de achados. |
| **Máquina de estados** | Implementada para registrar as transições manuais com justificativas. |

## Roadmap

| Versão | Situação e objetivo |
| --- | --- |
| **0.1** | Captura estática delimitada e gateway oficial Codex implementados. |
| **0.2** | Persistência e recuperação local de revisões implementadas. |
| **0.3** | BFS de diretórios, seleção greedy e orçamento local em bytes implementados. Evoluir o planejamento por grafos e cobertura. |
| **0.4** | Estados manuais e comparação textual de evidências implementados. Evoluir a revisão de evidências. |
| **0.5** | Skills candidatas, com responsabilidades e limites explícitos. |
| **0.6** | Gateway multiprovedor e integração futura com Claude por interface oficial. |
| **0.7** | Avaliador offline e exemplo sintético implementados. Preparar benchmark controlado com dados autorizados. |
| **1.0** | Interface de terminal (**TUI**) para operação e revisão humana. |

As versões indicam áreas de evolução. A existência de componentes não implica conclusão integral de uma versão.

## Benchmark

O avaliador offline `benchmarks/score.py` compara IDs de achados com referências rotuladas e calcula contagens, precisão e recall. Ele exige os mesmos casos em todos os grupos e rejeita IDs duplicados em um mesmo caso. `benchmarks/synthetic.json` contém dados inventados para exercitar o avaliador. Seus valores não são resultados de modelos.

Uma comparação futura pode avaliar quatro grupos sobre os mesmos casos e escopos: **Codex sem harness**, **Codex com harness**, **Claude sem harness** e **Claude com harness**. Deve registrar versões e configurações, usar critérios equivalentes e considerar tempo, chamadas, tokens e custo, inclusive o custo do harness. Diferenças entre provedores e prompts precisam constar no relatório.

O conjunto deve usar dados sintéticos ou repositórios explicitamente autorizados e incluir casos positivos e negativos com referência conhecida. Antes da avaliação, é preciso congelar o corpus e os critérios. Registrar possível contaminação por dados de treinamento, cobertura, recusas e avaliações incompletas. Avaliadores independentes e cegos para o grupo devem resolver discordâncias. Casos inconclusivos ficam fora do conjunto pontuado e são relatados à parte.

Para casos avaliáveis, **VP** são achados corretos, **FP** são achados incorretos e **FN** são problemas de referência não encontrados. Os IDs devem ser únicos por caso e os critérios de correspondência devem ser divulgados:

- **Precisão = VP / (VP + FP)**. Com `VP + FP = 0`, o avaliador retorna `null` para indicar valor não definido.
- **Recall = VP / (VP + FN)**. Com `VP + FN = 0`, o avaliador retorna `null` para indicar valor não definido.

Um relatório de comparação deve incluir contagens, cobertura, incerteza e custos por grupo, além das métricas agregadas.
