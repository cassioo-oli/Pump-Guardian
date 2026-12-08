# Pump Guardian — aviso antes do alarme da HIGRA

Protótipo para o **Desafio SESI – Saúde da Bomba pelos Dados (HIGRA)**. O sistema lê a planilha de leituras e aprende o normal da bomba. Depois aplica regras escritas à mão, sem inteligência artificial, e avisa quando a bomba começa a sair do normal, **antes** do alarme de limite fixo da HIGRA.

## Como rodar

No terminal **PowerShell** do VS Code, execute:

```powershell
Set-Location 'C:\Users\cassi\Documents\Codex\Pump-Guardian'
npm.cmd run dev
```

No **Prompt de Comando (CMD)**, execute:

```cmd
cd /d "C:\Users\cassi\Documents\Codex\Pump-Guardian"
npm run dev
```

Requer Node.js com npm e Python 3.10 ou superior. O comando prepara o suporte ao Excel se necessário e mostra o endereço local depois de verificar a página. Abra o link exibido e mantenha o terminal aberto. A porta pode mudar a cada execução. Use **Ctrl+C** para encerrar.

Como alternativa, dê dois cliques em **Abrir Pump Guardian.cmd**. O iniciador procura Python 3.10 ou superior na `.venv`, nos comandos `py`/`python` e, quando disponível, na instalação local do Codex. Confere o openpyxl em cada abertura; se precisar instalar dependências, usa uma `.venv` do projeto. Depois escolhe uma porta livre e abre o navegador. Mantenha a janela aberta durante o uso.

Manualmente, na raiz do projeto:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
.\.venv\Scripts\python.exe backend/server.py
```

Abra http://127.0.0.1:8000 e envie a planilha na aba **Dados**. O modo `--teste` usa um banco temporário.

## Testar com a planilha do desafio

1. Aba **Dados** → envie `Dados_Saae_Linhares_1mes.xlsx`. A importação leva alguns segundos.
2. Aba **Painel da bomba** → clique em **▶ Simular o mês**. O sistema avança pelos dias e, em cada momento, só conhece o passado. A cada possível problema encontrado, a simulação pausa e um aviso aparece no meio da tela (1º, 2º, 3º…). Clique em **Continuar até o próximo** para seguir.
3. Aba **Alertas** → mostra os possíveis problemas na ordem em que apareceram, com a mensagem para o operador e o motivo.
4. Aba **Regras e normal** → mostra as regras no formato do template e a tabela do normal com pesos. Escolha outro período, clique em **Ver o normal deste período** e depois em **Usar como normal** para recalcular os alertas.

A tela mostra só os alertas. A comparação com o alarme da HIGRA fica fora da tela e continua disponível em `/api/avaliacao-eventos`, para conferência.

Resultado na planilha do desafio, com o período normal padrão de 01 a 08/06/2026:

| Evento | Alarme HIGRA | Aviso do Pump Guardian | Antecedência |
|---|---|---|---|
| E1 Cavitação | 09/06 14:29 | 09/06 14:21 (R1) | 8 min |
| E2 Problema elétrico | 11/06 12:03 | 11/06 10:05 (R2) | 1 h 58 min |
| E3 Mancal | 15/06 09:32 | 13/06 07:15 (R3) | 2 d 2 h 17 min |
| E4 Rotor / entupimento | 27/06 06:56 | 22/06 22:25 (R4) | 4 d 8 h 31 min |

**4 de 4 avisados antes do alarme, antecedência média de 1 d 15 h, 0 avisos falsos.** O sensor travado (18/06), o pico isolado (21/06 11:17), a falha de comunicação (23/06, 48 min) e as paradas noturnas não geraram aviso.

Importante: as regras foram ajustadas olhando esta mesma amostra, então esse resultado não é uma validação independente. Para medir de verdade, congele as regras e rode em outro mês de dados.

## Como funciona

**Normal (Entrega 1).** O usuário escolhe o período em que a bomba se comportou normal. Isso pode ser feito no **Painel da bomba** (campo "Período normal da bomba") ou na aba **Regras e normal**, onde dá para ver a tabela antes de aplicar. O período fica salvo por bomba. Sem escolha, o sistema usa os 8 primeiros dias com dados (01/06 a 08/06 nesta planilha). As regras só começam a avisar no dia seguinte ao fim do período. O período precisa ter pelo menos 720 leituras com a bomba ligada e deixar pelo menos um dia de dados depois dele. Só entram leituras com rotação maior que zero. Para cada sinal, calcula o normal **de cada hora do dia**, porque a carga muda ao longo do dia (a corrente vai de ~300 A à noite a ~450 A no meio do dia). "Quanto varia no normal" é 3 × o desvio-padrão das leituras em torno do normal do horário. Os pesos vão de 0 a 10: vibração e mancal radial valem 10; tensão vale 3.

**Regras (Entrega 2).** Cada regra compara com o normal, olha uma janela e exige persistência:

| # | Regra | Condição | Janela | Persistência | Desconto |
|---|---|---|---|---|---|
| R1 | Cavitação | vibração ≥ 1,3 × normal, subindo rápido (+0,4 mm/s sobre a última hora) e pressão variando ≥ 2 mca | mediana 5 min / 10 min | 3 min | 35 |
| R2 | Desbalanceamento elétrico | tensão de uma fase 2,5 V abaixo das outras (além do normal) e estator 1 °C mais quente ou corrente 2 % maior nessa fase | média 15 min | 15 min | 25 |
| R3 | Mancal esquentando | radial − axial 1,5 °C acima do normal e subindo, com vibração 8 % acima do normal | média 6 h | 3 h | 20 a 40 |
| R4 | Bomba fazendo força à toa | vazão por corrente ≤ 97 % do normal e rendimento 1 ponto abaixo | média 24 h | 24 h | 15 a 25 |

**Nota (0 a 100).** Nota = 100 − desconto de cada sinal fora da faixa normal − desconto de cada regra ativa. O desconto de um sinal é peso × (desvio ÷ variação normal), só quando o desvio passa da variação, até 3 × peso. A nota do dia é a média das horas em que a bomba estava ligada.

**Armadilhas.** Com a bomba desligada (rotação 0), nenhuma regra roda. Um sinal com o mesmo valor por 30 leituras seguidas é tratado como sensor travado e sai do cálculo até voltar a variar. Um pico isolado é ignorado pela mediana e pelas médias, e também sai da média da hora. Um trecho sem linhas não é preenchido, e as janelas curtas recomeçam depois dele.

**Quantos dias até o alarme.** Para mancal e rotor, uma reta sobre as últimas horas estima quando o sinal cruza o limite fixo. Os limites usados são radial 55 °C e vazão 88 % do normal do horário. Eles estão em `ALARM_LIMITS` e precisam ser confirmados com a HIGRA.

**Sem olhar o futuro.** O motor reproduz as leituras minuto a minuto. A coluna `Alarme` e a aba `Eventos` só entram depois, para medir a antecedência. A aba de gabarito da planilha nunca é lida.

## Organização

- `backend/server.py`: recebe as requisições, lê CSV/Excel e guarda a aba Eventos.
- `backend/database.py`: valida e salva leituras e eventos no SQLite.
- `backend/event_evaluation.py`: calcula o normal, roda as regras, a nota, as armadilhas e o confronto com os eventos. Os parâmetros das regras ficam no topo do arquivo.
- `frontend/history.js`: painel, simulação, confronto, regras e dados.
- `frontend/pump3d.js`: modelo 3D. A região da regra ativa acende em vermelho.
- `backend/pump_guardian.db`: banco criado automaticamente e ignorado pelo Git.

## Dados e importação

O CSV aceita vírgula, ponto e vírgula ou tabulação como separador, em UTF-8 ou Windows-1252. No Excel, as leituras vêm da aba **Relatório Operacional**, e a aba **Eventos**, se existir, é guardada para o confronto. O limite é de 25 MB por envio. Arquivos idênticos são reconhecidos pelo conteúdo, e valores conflitantes cancelam a importação inteira. Faça backup do banco com o servidor fechado.

O modelo 3D é uma reconstrução visual a partir da [foto da bomba submersa da HIGRA](https://higra.com.br/bomba-submersa/). Não é um CAD nem um gêmeo digital. O Three.js 0.187.0 está em `frontend/vendor/three/`, com licença MIT.


## Novo projeto e interface

Esta pasta é um repositório Git independente, extraído de `higra.zip`. Nenhum commit inicial foi criado automaticamente. O banco recebido continua disponível localmente e está excluído do Git, assim como ambientes Python e caches.

O painel de simulação fica no fluxo da página, sem acompanhar a rolagem. O gráfico foi retirado: use reproduzir/pausar, a barra de tempo e os atalhos de alertas. A tabela diária continua em Dados. Descontos, evidências e configurações detalhadas ficam em seções expansíveis. As regras e os cálculos do backend foram preservados.

A identidade visual está em `frontend/interface.css`, carregada após a base. O novo layout usa espaço, tipografia e contraste para priorizar as ações do operador, com adaptação para celular e respeito à preferência por movimento reduzido.
