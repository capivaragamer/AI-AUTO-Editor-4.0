# Auditoria técnica inicial — AI Auto Editor 4.0

Data: 2026-12-20  
Base auditada: branch `main` (snapshot preservado em `backup/pre-upgrade-2026-12-20`)  
Branch de trabalho: `upgrade/audit-and-hardening`

## Escopo e limites desta auditoria

Foi feita leitura estática do inventário completo do repositório e revisão dos módulos centrais de análise, montagem, editor, hardware, áudio, exportação, configuração, testes e empacotamento. A auditoria confirma o que o código implementa; **não equivale a executar a aplicação**.

Não foi possível, pelo acesso remoto ao GitHub, executar o projeto no Windows do usuário, usar a RTX 3070, baixar pesos, medir VRAM/latência, abrir a interface PySide6 real ou reproduzir o stuttering em gravações reais. Nenhum desses testes é declarado como aprovado.

## 1. Inventário encontrado

O repositório contém os diretórios `ai`, `analysis`, `app`, `audio`, `cache`, `editor`, `hardware`, `history`, `installer`, `media`, `preview`, `projects`, `render`, `resources`, `tests`, `timeline` e `ui`, além de scripts BAT, documentação e requisitos.

A arquitetura é modular: `editor/model.py` é o modelo central do projeto; `timeline/` e `editor/ops.py` tratam operações; `analysis/` gera sinais e momentos; `ai/montage.py` seleciona segmentos; `preview/` e `render/` usam o mesmo projeto; `history/` registra intervalos exportados.

Dependências declaradas:
- Execução: PySide6, NumPy, OpenCV headless, Pillow, psutil, nvidia-ml-py, Faster-Whisper.
- GPU do Whisper: pacotes cuBLAS/cuDNN CUDA 12.
- Desenvolvimento: SciPy e PyInstaller.
- O núcleo atual **não declara PyTorch, Transformers, Ultralytics, PySceneDetect, Silero VAD, BEATs, VideoMAE ou InternVideo**.

O catálogo atual de modelos expõe Whisper (tiny a large-v3) e Ollama Qwen 2.5 7B/3B. Não há adaptadores de inferência para os novos modelos solicitados.

## 2. Classificação — MANTER

### Núcleo do projeto e preservação
- **Modelo único de edição e persistência** (`editor/model.py`, `projects/`): manter. É a base para não duplicar estado entre IA, timeline, prévia e render.
- **Operações de edição e undo/redo** (`editor/ops.py`): manter como base. Há cobertura de operações e invariantes nos testes.
- **Timeline desacoplada do Qt** (`timeline/`): manter. Geometria, hit-test e controlador são separados da camada de desenho.
- **Identidade visual e organização da interface** (`ui/theme.py`, `ui/main_window.py`, `ui/page_edit.py`, recursos): manter. Não há motivo para redesenhar a interface.
- **Importação, probe e preparação de mídia** (`media/`): manter como infraestrutura; testar no Windows e em arquivos OBS reais.
- **Cache, projetos, autosave e histórico** (`cache/`, `projects/`, `history/`): manter; não limpar nem migrar dados do usuário como parte da atualização.
- **Mixer PCM e estrutura de áudio** (`audio/`, `media/pcm.py`): manter como base, sujeita a teste auditivo e de sincronização no Windows.
- **Montagem com diversidade e histórico** (`ai/montage.py`, `editor/assemble.py`): manter o planejador e a integração com a timeline; melhorar as evidências que alimentam o score.
- **Render por partes, validação e fallback** (`render/`): manter como base. A codificação NVENC só é escolhida após uma sonda real curta; o exportador tenta CPU se NVENC falhar durante o render.

## 3. Classificação — CORRIGIR / EVOLUIR

### Reconhecimento de gameplay
- `analysis/signals_visual.py` amostra 8 quadros/s em 160×90 e calcula movimento, brilho, cor de fogo, fluxo óptico, tremor e cortes. Isso é útil como pré-filtro barato, mas não identifica semanticamente kill, aeronave, veículo, menu ou loading. Movimento/caos não é prova de combate.
- `analysis/moments.py` funde sinais e gera candidatos; o pipeline não tem uma classe explícita de estado de cena (loading/menu/gameplay) nem bloqueio forte de falso positivo para loading.
- `analysis/events.py` classifica eventos de áudio por características acústicas. Os testes atuais são com eventos sintéticos; isso não comprova separação robusta entre música de jogos, tiros, explosões, motores e fala em capturas reais.
- O Whisper é usado para transcrição/pistas textuais; não é um classificador geral de vocalizações nem um detector confiável de risadas isoladamente.
- A análise visual guarda miniaturas, mas o fluxo de fusão não chama um modelo visual multimodal. O campo `ollama_vision_model` existe em configurações, porém não foi encontrado caminho de uso efetivo no pipeline revisto.
- A fusão atual não devolve um registro uniforme por modelo com modelo, evento, intervalo, confiança e evidências. Criar esse contrato é pré-requisito da orquestração multimodelo.

### Montagem
- O planejador usa pontuação, categorias, distribuição temporal, histórico e aleatoriedade determinística por seed. A seed vem de `project.montage.generation`; é necessário verificar no Windows que ela avança após cada geração e que os resultados realmente variam.
- A diversidade atual opera sobre categorias/sessões, mas não possui embeddings semânticos nem verificação multimodal de eventos equivalentes. Melhorar diversidade depois de melhorar a qualidade dos momentos, sem remover o histórico de partes inéditas.
- O planejador deve receber estados negativos (loading/menu/pausa) e confiança/evidências multimodais para bloquear trechos ruins antes de selecionar.

### Interface e timeline
- `ui/page_edit.py` usa QSplitter em três colunas e um divisor vertical; não há limites mínimos explícitos para todas as áreas internas. É um ponto concreto para investigar o corte/clip ao redimensionar.
- O editor manual tem implementação real (mover, aparar, dividir, duplicar, excluir, múltiplas faixas, atalhos, menu de contexto, desfazer/refazer). Não há evidência estática para justificar substituí-lo.
- A implementação da timeline tem testes de lógica com Qt simulado; o README afirma explicitamente que PySide6 real e aparência no Windows ainda não foram testados.
- A documentação informa volume por clipe, não ganho/automação independente por faixa. Isso deve ser tratado como melhoria funcional, não como algo já concluído.

### Exportação / stuttering
- O exportador renderiza segmentos em partes, concatena as partes com stream copy e adiciona o áudio PCM mixado. A grade de quadros é explícita no grafo.
- Os testes existentes comparam quadros e sincronização em arquivos sintéticos, mas não exercitam gravações reais VFR de OBS, diferentes timebases, codecs e combinações de FPS, nem a reprodução em TVs/players.
- O código ainda precisa registrar metadados por parte (FPS/timebase/frame count/PTS inicial-final), validar continuidade de timestamps e executar teste de movimento contínuo em material real. Não há base para apontar uma causa única do stuttering sem um arquivo problemático e log de exportação.
- NVDEC é atualmente inferido pela presença de `cuda` na lista de acelerações do FFmpeg; isso não prova decodificação bem-sucedida de um arquivo real. A sonda de NVENC faz uma codificação pequena real, mas ainda precisa ser executada no PC do usuário.

### Gerenciador de GPU
- `hardware/gpu_gate.py` coordena Whisper/Ollama e descarrega o outro backend registrado. É uma boa base, mas não é um gerenciador universal de VRAM para múltiplos backends.
- A telemetria e `torch.cuda.is_available()` isoladamente não bastariam. Cada backend novo deverá fazer inferência de teste, registrar dispositivo/precisão/uso de memória e tratar OOM com fallback.
- Os limites configuráveis reservam VRAM, mas as necessidades reais dos novos modelos não foram medidas nesta RTX 3070.

## 4. Classificação — SUBSTITUIR / NÃO ADOTAR COMO ESTÁ

- **Substituir a decisão semântica baseada somente em heurísticas de movimento/áudio** por uma fusão com evidências de modelos especializados. Não remover os sinais existentes: eles continuam úteis para pré-seleção e fallback.
- **Não substituir a arquitetura do editor, timeline, importação, projetos, histórico ou exportador inteiro.** A auditoria não encontrou justificativa para reconstrução.
- **Não instalar os nove modelos como um conjunto simultâneo.** Isso consumiria recursos sem evidência de ganho e criaria conflitos de dependências. Integrar adaptadores opcionais e executar sequencialmente/sob demanda.
- **Não usar YOLO11x COCO como detector de kills/explosões.** Classes genéricas de pessoas/veículos/aeronaves fornecem evidência, mas não são rótulos de gameplay nem detectam causalidade de acidente ou eliminação. Avaliar classes e desempenho antes de adotar.
- **Não tratar PySceneDetect como detector de ação.** Usá-lo somente para limites/candidatos de cenas.
- **Não manter VideoMAE V2 e InternVideo2.5 permanentemente ativos sem benchmark.** São alternativas de avaliação; selecionar com o mesmo conjunto rotulado e métricas comparáveis.
- **Não substituir Faster-Whisper por Whisper PyTorch por padrão.** Faster-Whisper/CTranslate2 já é a rota declarada e tende a ser mais adequada ao ambiente local; comparar large-v3 e turbo com gravações portuguesas reais antes da escolha final.

## 5. Avaliação inicial dos modelos solicitados

Status de todos os modelos abaixo: **não instalados, não integrados e não testados neste repositório**.

| Modelo/componente | Decisão inicial | Papel proposto / ressalva |
|---|---|---|
| Qwen3-VL-8B-Instruct | Avaliar como principal VLM | Interpretar sequências curtas com timestamps e evidências. Necessita backend multimodal compatível e quantização. Não presumir que a RTX 3070 8 GB comporte modelo + encoder visual com folga. |
| Qwen3-VL-8B-Thinking | Avaliar sob demanda | Segunda opinião apenas para ambiguidades. Maior custo/latência; nunca executar em todos os candidatos por padrão. |
| VideoMAE V2 | Benchmark A/B | Classificador temporal de ações, sujeito ao domínio dos dados de treino; gameplay pode divergir de datasets convencionais. |
| InternVideo2.5 | Benchmark A/B | Modelo multimodal de vídeo mais abrangente, mas custo de VRAM/instalação e integração maiores. Não manter junto ao VideoMAE sem ganho medido. |
| YOLO11x + ByteTrack | Avaliar seletivamente | Objetos e trajetórias; classes COCO podem não cobrir aeronaves/veículos de forma suficiente e não identificam kills. ByteTrack rastreia detecções, não entende eventos. |
| Whisper large-v3 | Comparar com turbo | Referência de qualidade para fala; VRAM/tempo devem ser medidos com CTranslate2 na máquina-alvo. |
| BEATs iter3 AS2M | Avaliar adaptador de áudio | Classificação de eventos sonoros; confirmar licença, checkpoint, classes e inferência local antes da integração. |
| Silero VAD | Candidato a integrar | Separação de fala/silêncio; não separa sozinho música e efeitos complexos, nem detecta risada como semântica. |
| PySceneDetect AdaptiveDetector | Candidato leve | Segmentação de cenas, nunca evidência de ação. |

A RTX 3070 possui 8 GB de VRAM. A capacidade de armazenamento de 3 TB permite manter checkpoints, mas não aumenta VRAM. O orçamento real deve considerar desktop/monitores e carregar somente um modelo pesado por vez.

## 6. Plano técnico por fases

1. **Auditoria e preservação (esta fase):** snapshot Git criado; inventário e relatório registrados. Não alterar módulos funcionais antes de aprovar o plano.
2. **Base de avaliação:** criar dataset local com clipes curtos rotulados (ação, loading/menu, música, fala, explosão, tiros, colisão, aeronave, humor), ferramenta de revisão e métricas precision/recall/F1/IoU de timestamps; usar gravações reais do usuário e amostras sintéticas apenas como testes unitários.
3. **Contrato de evidências:** introduzir resultados tipados por backend (nome/versão, classe, start/end, confiança, evidências, dispositivo, latência e VRAM), com cache versionado e cancelamento.
4. **Primeiro incremento multimodal:** VAD + BEATs para áudio e Qwen3-VL Instruct para reclassificar apenas candidatos selecionados;Thinking só para discordâncias. Manter heurísticas como pré-filtro e fallback.
5. **Comparação temporal:** medir VideoMAE V2 contra InternVideo2.5 com o mesmo dataset; adotar no máximo o melhor candidato por qualidade/custo. YOLO11x/ByteTrack apenas para cenas em que objetos e trajetória agreguem evidência.
6. **Montagem:** usar evidências e estados negativos na pontuação; garantir seed nova por geração, diversidade semântica e preservação de contexto/histórico.
7. **Interface/editor:** corrigir limites de splitters e validar cada ação no Qt real; adicionar feedback persistente sem prometer fine-tuning automático.
8. **Exportação:** instrumentar PTS/timebase por parte, criar testes VFR/CFR e movimento contínuo, reproduzir o arquivo de referência do usuário, ajustar concat/fps apenas com evidência.
9. **Validação Windows/GPU:** instalar dependências em ambiente isolado, inferência real por backend, monitoramento NVML, testes de UI PySide6, importação/exportação e empacotado.
10. **Executável:** somente após testes no Windows e aceite dos resultados. Não gerar agora.

## 7. Backup e recuperação

- Snapshot preservado no GitHub: `backup/pre-upgrade-2026-12-20`.
- Branch isolada para evolução: `upgrade/audit-and-hardening`.
- `main` permanece intacta nesta fase.
- O backup é do conteúdo versionado no Git. Dados fora do repositório (projetos, cache, histórico, modelos, vídeos e configurações em %APPDATA%) não são copiados pelo Git e devem permanecer intocados no PC do usuário.

## 8. Bloqueios necessários para os testes reais

Para concluir os testes que dependem da máquina-alvo, será necessário:
- Um clipe real de GTA V com loading/menu e gameplay.
- Um clipe real de Battlefield/CoD com ação, tiros/explosões e, se possível, aeronave/colisão.
- Um clipe com música de fundo e conversa sem ação.
- Um arquivo exportado que apresente stuttering e, se possível, o log correspondente.

Os arquivos podem ser curtos (30–90 s) e não precisam conter o vídeo completo. Sem esse conjunto, não serão inventadas métricas de precisão/recall nem declarações de aprovação.

## 9. Resultado desta fase

- Auditoria estática do inventário e dos módulos centrais: **concluída**.
- Relatório de auditoria: **registrado neste arquivo**.
- Backup versionado: **criado**.
- Plano de evolução: **definido**.
- Novos modelos: **ainda não instalados nem integrados**.
- Testes Windows/RTX 3070/gameplay real: **pendentes**.
- Executável: **não gerado**.
