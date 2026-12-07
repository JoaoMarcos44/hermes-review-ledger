# ANACONDA

Harness de revisão defensiva para repositórios Git autorizados. O operador escolhe o escopo, o ANACONDA planeja uma revisão estática e o Codex recebe apenas os arquivos selecionados no corpo do prompt. O Hermes Review Ledger guarda o commit, o modelo solicitado, as citações, as decisões humanas e a cobertura.

## Começar pelo plano offline

Para instalar o comando a partir deste checkout, execute `python -m pip install .`
no ambiente Python que deseja usar. Com a pasta de scripts desse ambiente no PATH,
digite `anaconda` em qualquer diretório para abrir o prompt com a cobra. Também
é possível iniciar a sessão com `python harness.py` na raiz do checkout.

```text
/repo C:\lab\meu-projeto
/escopo src
/plano
/sair
```

Use `/ajuda` para listar os comandos. `/plano` faz a seleção local. `/auditar`
mostra o destino e pede confirmação antes de enviar código ao modelo.
`anaconda --help` lista as opções para uso em scripts.

Abra o PowerShell na pasta `ANACONDA`. O uso direto pelo checkout requer Python 3.12 a 3.14 e Git. A revisão online também requer o Codex CLI oficial no PATH, com login já feito pelo operador. No Windows o adaptador usa `codex.exe`.

```powershell
python harness.py --help
python harness.py --repo C:\lab\meu-projeto --scope src --plan --budget-tokens 32000 --authorized
```

Substitua o caminho pelo de um repositório autorizado com pelo menos um commit. O escopo é um arquivo ou diretório relativo à raiz, com barras `/`. Use `.` para a raiz. O JSON do plano mostra o commit, os módulos, a prioridade, a seleção e as omissões. Essa operação pode ser feita sem conta de modelo.

A captura lê objetos de `HEAD` diretamente do Git. Edições sem commit não entram na revisão. O limite inicial é de 32 arquivos, 48 KiB por arquivo e 96 KiB no conjunto de fontes. A captura aceita extensões de código explícitas e contabiliza omissões como arquivos ocultos, links, submódulos, binários e nomes comumente associados a credenciais. Uma chave embutida em um arquivo de código comum ainda pode entrar na seleção. Use um checkout autorizado e preparado para o provedor escolhido.

A busca em largura percorre os diretórios representados na captura. A seleção gulosa prioriza os arquivos capturados por criticidade do nome, quantidade de linhas, cobertura anterior de conteúdo idêntico e custo em bytes. Se o limite de captura omitir um módulo, selecione-o com um escopo mais estreito. Para planejar, `--budget-tokens` reserva uma unidade por byte UTF-8 do prompt montado pelo harness, inclusive instruções locais e serialização. O serviço pode acrescentar instruções, consumir tokens de saída e usar outra tokenização. O orçamento local não fixa a cobrança nem o total de tokens. [Simulador dos pesos](simulador-anaconda.html)

## Executar uma auditoria

```powershell
codex --version
codex login status
python harness.py --repo C:\lab\meu-projeto --scope src --model gpt-6.2-astra --authorized
```

A auditoria envia o prompt ao provedor usando `codex exec`, consome uma chamada e imprime o relatório JSON com `audit_id`. O modelo é escolhido pelo operador. Para solicitar o programa oficial em uma conta habilitada, acrescente `--blue` e informe o modelo autorizado. O adaptador traduz essa opção para `--cyber-access-program daybreak_blue`. A disponibilidade depende da conta e do servidor. O contrato de CLI foi conferido na versão 0.174.0. [Documentação oficial do Codex](https://developers.openai.com/codex/noninteractive)

O processo do provedor recebe o texto por stdin, começa em uma pasta temporária vazia e usa política de shell somente leitura, modo efêmero e opções que desabilitam shell, pesquisa, apps, plugins e multiagentes. A saída JSONL é examinada. Um erro, uma ação de ferramenta registrada, uma resposta inválida ou uma citação incompatível interrompe o registro do relatório. O limite é de 180 segundos e uma auditoria por diretório de Ledger. A CLI possui suas próprias camadas de configuração. Para isolamento de máquina e credenciais, use um ambiente dedicado. O ANACONDA não fornece uma VM nem executa scripts de build, testes ou instalação do alvo.

## Trabalhar com as evidências

O diretório de dados padrão é `.anaconda` no diretório atual. Para compartilhar o mesmo SQLite com um perfil existente, passe `--ledger-dir` com o diretório de dados do plugin que contém `review-ledger.sqlite3`. Use o mesmo caminho em todas as operações. As revisões locais ficam nas tabelas `anaconda_*`, identificadas pelo repositório local, sem criar PRs no histórico nativo do Hermes.

```powershell
python harness.py --report AUDIT_ID
python harness.py --report AUDIT_ID --format markdown | Out-File -Encoding utf8 revisao.md
python harness.py --status FINDING_ID
python harness.py --transition FINDING_ID --to UNDER_REVIEW --note "Conferindo a regra aplicada ao campo."
python harness.py --repo C:\lab\meu-projeto --compare AUDIT_ID --authorized
```

Substitua os IDs pelos impressos na auditoria. Cada achado nasce como `HYPOTHESIS`. O arquivo, a linha e a citação precisam coincidir com a fonte enviada. O operador decide se a interpretação procede, registra a justificativa de cada transição e decide se entrega o Markdown aos mantenedores. Antes de compartilhar, revise as citações e o caminho local presente nos metadados.

Após um novo commit, `--compare` faz uma rechecagem local. O resultado diferencia trecho na mesma linha, trecho movido, evidência alterada, ocorrência ambígua e arquivo fora da cobertura. A mudança de um trecho nunca promove o achado para `PATCHED` automaticamente.

## Avaliar o harness

```powershell
python benchmarks/score.py benchmarks/synthetic.json
```

O avaliador calcula precisão e recall sobre rótulos fornecidos. A demonstração contém dados fictícios. O guia de arquitetura descreve o desenho de uma comparação futura usando as mesmas tarefas nos quatro grupos. [Arquitetura e benchmark](arquitetura-anaconda.md)

Os testes locais do ANACONDA usam repositórios e respostas sintéticas. Para rodá-los em uma cópia de teste com pytest instalado, execute `python -m pytest -q (Get-ChildItem .\tests\test_anaconda_*.py).FullName` no PowerShell.
