# Pump Guardian

Sistema de apoio à manutenção de bombas do Desafio SENAI – Saúde da Bomba (HIGRA). O Pump Guardian importa leituras operacionais em CSV ou Excel, define o comportamento normal de cada bomba, aplica regras transparentes e apresenta notas de saúde e avisos para orientar inspeções.

O sistema usa regras estatísticas e persistência temporal, sem inteligência artificial ou aprendizado de máquina. Os avisos são indicadores de inspeção, não confirmação de falha física nem garantia de previsão da data da falha.

## O que o sistema faz

- Importa leituras de CSV ou XLSX pela interface e guarda dados no SQLite.
- Calcula uma referência por bomba a partir de um período escolhido.
- Avalia leituras minuto a minuto, comparando os sinais com o comportamento normal daquele horário.
- Mostra nota de saúde de 0 a 100, avisos ativos, sinais envolvidos e região associada no modelo 3D.
- Permite reproduzir o mês no painel e consultar avisos anteriores, notas diárias, regras e leituras salvas.
- Quando o Excel contém a aba `Eventos`, compara os avisos com os alarmes anotados depois do processamento. Os eventos reais não entram no cálculo dos avisos.

## Executar no Windows

Requisitos: Node.js com npm e Python 3.10 ou superior. Abra um terminal na pasta do projeto.

No PowerShell do VS Code:

```powershell
npm.cmd run dev
```

No Prompt de Comando:

```cmd
npm run dev
```

O iniciador confere o servidor, prepara o `openpyxl` numa `.venv` se necessário e mostra o endereço local disponível. Abra o endereço exibido no navegador e mantenha o terminal aberto durante o uso. Encerre com `Ctrl+C`. Para abrir pelo Explorador de Arquivos, execute `Abrir Pump Guardian.cmd`.

O servidor local pode ser iniciado diretamente com Python:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
.\.venv\Scripts\python.exe backend/server.py
```

Nesse modo, abra `http://127.0.0.1:8000`. O modo `--teste` verifica a página e a importação CSV usando um banco temporário.

## Fluxo de uso

1. Em **Dados**, importe o CSV ou Excel da bomba. O Excel usa a aba `Relatório Operacional` e pode incluir a aba `Eventos` para avaliação posterior.
2. Selecione a bomba no cabeçalho.
3. Em **Referência e regras**, escolha e confira o período normal. A referência inicial de junho para a bomba SAAE Linhares 01 usa 01/06 a 08/06/2026. Só entram leituras com rotação maior que zero.
4. Em **Painel da bomba**, reproduza o histórico para observar nota e avisos na ordem temporal. A simulação usa somente dados disponíveis até cada instante.
5. Consulte **Alertas** para rever avisos, horários, condições e sinais associados.

O período de referência fica salvo por bomba. Sem um período escolhido, o sistema utiliza os oito primeiros dias disponíveis como padrão. São necessárias pelo menos 720 leituras com a bomba ligada no período de referência e pelo menos um dia de dados posterior para iniciar a avaliação.

## Regras avaliadas

Cada regra define uma condição observável, uma janela de cálculo e um tempo mínimo de persistência.

| Regra | Possível condição | Janela e persistência | Desconto documentado |
|---|---|---|---:|
| R1 · Cavitação | Vibração acima de 1,3 vez o normal do horário, aumento rápido e oscilação de pressão | Mediana de 5 min, pressão em janela de 10 min; 3 min | 35 pontos |
| R2 · Desbalanceamento elétrico | Diferença de tensão entre fases acompanhada por aquecimento do estator ou corrente desequilibrada | Média de 15 min; 15 min | 25 pontos |
| R3 · Mancal esquentando | Diferença térmica radial e axial acima do normal, com tendência e vibração elevada | Média de 6 h; 3 h | 20 pontos, mais 10 por 5 °C de diferença acima do normal, até 40 |
| R4 · Bomba fazendo força à toa | Vazão por corrente em até 97% do normal e rendimento pelo menos 1 ponto abaixo | Média de 24 h; 24 h | 15 pontos, mais 2 por ponto de rendimento perdido além de 2 pontos percentuais |

Os descontos das regras são aplicados enquanto elas permanecem ativas. Os valores dos sinais e condições observados aparecem no painel para permitir a conferência da nota.

### Referência e nota

A referência calcula o normal de cada sinal para cada hora do dia, pois carga e consumo variam ao longo do horário. A variação normal é três vezes o desvio-padrão em torno da média daquele horário. Os pesos de 0 a 10 representam a contribuição de cada sinal à nota. Vibração e mancal radial têm peso alto; sinais de rendimento, vazão e corrente têm peso intermediário; tensão tem peso menor.

A nota horária parte de 100, desconta sinais fora da faixa normal e regras ativas, e fica limitada entre 0 e 100. Para um sinal, o desconto é `peso × (desvio ÷ variação normal)`, limitado a três vezes o peso. A nota diária é a média das horas avaliadas com a bomba ligada. Horas desligadas ou sem dados suficientes não recebem nota.

### Qualidade dos dados

- Rotação igual a zero suspende regras e descontos durante a parada.
- Trinta leituras seguidas com o mesmo valor sinalizam um sensor possivelmente travado, que sai do cálculo até voltar a variar.
- Medianas e médias em janelas reduzem o efeito de picos isolados.
- Lacunas não são preenchidas com valores estimados. As janelas curtas recomeçam após um trecho sem dados.

## Resultado de referência documentado

O relatório final apresenta uma amostra de junho de 2026 com 43.152 leituras da bomba `saaelinhares_01`, aproximadamente uma leitura por minuto, e quatro eventos anotados. O período normal foi de 01/06 a 08/06, totalizando 10.776 leituras com a bomba ligada.

| Evento | Alarme anotado | Aviso | Antecedência ao alarme |
|---|---|---|---:|
| E1 · Cavitação | 09/06 14:29 | R1 · 09/06 14:21 | 8 min |
| E2 · Desbalanceamento de fase | 11/06 12:03 | R2 · 11/06 10:05 | 118 min |
| E3 · Mancal | 15/06 09:32 | R3 · 13/06 07:15 | 3.017 min |
| E4 · Rotor ou entupimento | 27/06 06:56 | R4 · 22/06 22:25 | 6.271 min |

Nesta amostra, o replay associou quatro avisos a quatro eventos e não associou avisos extras. A antecedência média foi de **1 dia, 15 horas e 13 minutos em relação aos alarmes anotados**. R1 e R2 foram confirmadas depois do início dos respectivos intervalos de evento anotados, embora antes do alarme. Portanto, o resultado mede antecedência ao alarme da planilha e não comprova que todas as falhas futuras foram previstas antes de começarem.

As regras foram avaliadas na mesma amostra usada para ajuste. O resultado é demonstrativo, não uma validação independente. Para medir generalização, é preciso congelar os parâmetros e testar em meses e bombas não usados no ajuste. A estimativa de tempo até um limite de sensor é uma tendência dos dados passados e não equivale a uma data confirmada de falha.

## Arquitetura e pastas

```text
backend/
  server.py              Servidor local e rotas HTTP
  database.py            Validação, importação e persistência SQLite
  event_evaluation.py    Referência, regras, notas, simulação e avaliação de eventos
  requirements.txt       Dependências Python
frontend/
  index.html             Estrutura e navegação da interface
  app.js                 Importação e ações gerais
  history.js             Painel, histórico, notas e avisos
  pump3d.js              Modelo 3D e destaques por região
  style.css              Estilos base
  interface.css          Apresentação e adaptação visual
  vendor/three/          Three.js e controles locais
package.json             Comando npm run dev
Abrir Pump Guardian.cmd  Iniciador para Windows
```

O banco `backend/pump_guardian.db` é criado localmente pelo servidor e ignorado pelo Git. Faça uma cópia de segurança com o servidor encerrado. O upload aceita CSV separado por vírgula, ponto e vírgula ou tabulação, em UTF-8 ou Windows-1252, e XLSX de até 25 MB. No Excel, a aba `Relatório Operacional` contém as leituras. A aba `Eventos`, se presente, é reservada à avaliação posterior.

O modelo 3D é uma reconstrução ilustrativa da bomba submersa HIGRA e não representa um modelo CAD ou gêmeo digital. Os destaques em vermelho indicam a região relacionada à regra do aviso e servem como orientação visual, não localizam nem confirmam o defeito físico. A biblioteca Three.js está incluída localmente em `frontend/vendor/three/` e usa licença MIT.

## Limitações e próximos passos

- Validar limites, pesos e regras com especialistas da HIGRA e registros de manutenção.
- Repetir a avaliação com regras congeladas em outros períodos e outras bombas.
- Medir o tempo de processamento da planilha em um computador de destino.
- Inserir capturas reais da tela, registros de validação com a HIGRA e demais referências efetivamente consultadas antes da entrega final.

Para consultar a base e os critérios completos usados pelo relatório, veja o [Relatório Final do Pump Guardian](C:/Users/cassi/Downloads/Relatorio-Final-Pump-Guardian-preenchido.pdf).
