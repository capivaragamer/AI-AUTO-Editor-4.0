# Reconstrução clean-room — AI Auto Editor

## Decisão

A implementação anterior não será usada como base de código. A nova versão será construída em pacote Python próprio, com fronteiras entre domínio, mídia, análise, IA, edição, renderização e interface. Não importar módulos antigos, não copiar funções antigas e não manter adaptadores para código legado.

## Requisitos funcionais

- Importar e organizar vídeos, áudios e imagens localmente.
- Analisar gameplays de GTA, Battlefield e Call of Duty para localizar combate, tiros, kills, explosões, aeronaves em queda, colisões e momentos cômicos/risadas.
- Separar fala, música, ruído e efeitos de jogo; fala ou música isoladas não podem ser confundidas automaticamente com ação.
- Gerar montagem automática editável, com cortes e justificativas visíveis.
- Editor manual com timeline multifaixas, seleção/movimentação/trim/split, undo/redo, preview e áudio.
- Exportar com FFmpeg, preferindo NVENC quando validado e oferecendo fallback informado.
- Projetos persistentes, histórico, configurações e cache com invalidação por configuração/modelo.
- Interface escura azul-marinho, redimensionável, sem painéis cortados.

## Arquitetura-alvo

- `core`: entidades, tipos, validação e eventos de domínio.
- `media`: probing, ingestão, thumbnails, waveform e cache de mídia.
- `analysis`: extração de sinais de áudio/vídeo e candidatos a eventos.
- `ai`: adaptadores isolados por modelo, catálogo, gestão de pesos e VRAM.
- `editing`: projeto, clips, tracks, operações transacionais e undo/redo.
- `timeline`: estado e interação da timeline multifaixas.
- `playback`: preview e sincronização áudio/vídeo.
- `render`: grafo de render, FFmpeg, NVENC, fallback e validação de saída.
- `persistence`: SQLite, migrações, projetos e histórico.
- `ui`: janelas, widgets e apresentação; sem lógica de domínio.
- `app`: composição de dependências e ciclo de vida.

## Política de modelos

Nenhum nome de modelo será tratado como integrado até existir adaptador real, teste de contrato, teste de execução e medição de VRAM/latência no hardware-alvo. Modelos serão opcionais e carregados sob demanda. A seleção final considerará qualidade para eventos de gameplay, licença, tamanho, quantização e RTX 3070 8 GB.

## Sequência de implementação

1. Contratos de domínio e configuração.
2. Persistência e projetos.
3. Ingestão e inspeção de mídia.
4. Timeline e operações de edição.
5. Preview e sincronização.
6. Renderização e exportação.
7. Pipeline de análise e avaliação de eventos.
8. Adaptadores IA e gestor de modelos.
9. Montagem automática.
10. Interface completa e integração.
11. Empacotamento Windows e testes em máquina real.

Cada função deve ser implementada e testada isoladamente antes de iniciar sua dependência seguinte. Cada subsistema terá um TXT vivo com checkpoints incrementais e commit SHA.

## Critérios de aceite

- Testes unitários e de integração aprovados no Windows.
- Testes com arquivos de vídeo reais, incluindo áudio, VFR, resoluções e codecs distintos.
- Teste de timeline manual e undo/redo em Qt real.
- Exportação FFmpeg verificada por ffprobe e reprodução integral do arquivo.
- NVENC só é considerado ativo após detecção e exportação real; caso contrário, informar fallback.
- IA avaliada em conjunto de clipes rotulados, com métricas de precisão/recall por classe e revisão de falsos positivos/negativos.
- Build limpo em Windows, instalação e inicialização do executável.
