# Arquitetura do AI AUTO EDITOR 4.0

## Princípios

1. **Um só modelo de edição** (`editor/model.py`). IA, timeline, prévia, propriedades e exportação leem/escrevem o mesmo `Project`. Não existe cópia
   paralela da montagem. Tempo da *montagem* (`clip.start/duration`) e tempo do *arquivo original* (`clip.src_in`; `src_out` é derivado) são sempre explícitos.
2. **Lógica sem Qt**. Tudo que decide algo (edição, timeline, análise, montagem, áudio, exportação) roda e é testado sem interface. A camada `ui/` é fina.
3. **Nada é simulado**: o FFmpeg é executado de verdade nos testes; quando algo não pode ser verificado (GPU, Whisper, Ollama, Qt real), isso é dito.
4. **Tudo na grade de quadros**: `ProjectSettings.snap()` quantiza posições/durações; `validate()` confere as invariantes (sem duração < 1 quadro, sem corte fora do
   arquivo, sem sobreposição na mesma faixa, faixa magnética sem buracos...).

## Fluxo de dados

```
 arquivos originais (somente leitura)
        │ media/probe  ─ fingerprint (conteúdo) ─►  MediaRef  ──────────────┐
        ▼                                                                   │
  thumbnails · waveform · proxy · cache PCM (background, prioridade baixa)  │
        ▼                                                                   ▼
 analysis/pipeline ─► sinais (áudio|imagem|fala) ─► moments ─► Project.moments
        │ cache por etapa (fingerprint)                                │
        ▼                                                              ▼
 ai/montage (histórico + diversidade + cortes) ──► editor/assemble ─► Project (UMA transação)
                                                                       │
        ┌──────────────────────────┬───────────────────────────────────┤
        ▼                          ▼                                   ▼
  timeline/ (scene+controller)  preview/ (Compositor + PreviewAudio)  render/ (graph + exporter)
        │ Editor/ops (transações)     │ mesmo layout.py                  │ mesmo audio/mixer + media/pcm
        ▼                             ▼                                  ▼
     usuário                       tela/alto-falante              arquivo final validado ─► history/store (SQLite)
```

## Modelo e desfazer (`editor/`)

* `Project` guarda `media`, `tracks`, `clips`, `moments`, `montage`, `analyses`. Mutações passam por `Project.transaction(label, merge_key)`: a transação registra só o
  **antes/depois** dos objetos tocados; desfazer/refazer restauram esses estados (sem copiar o projeto). Arrastos com `merge_key` viram um passo só.
* `Project.simulate(fn)` executa uma operação e a desfaz sem emitir eventos: é o que alimenta o fantasma do arraste (WYSIWYG).
* `editor/ops.py` (classe `Editor`): inserir, mover (reordena a faixa magnética), aparar, dividir, duplicar, excluir, propriedades, velocidade, separar áudio — cada uma
  garante as invariantes. `editor/assemble.py` aplica um plano de montagem em UMA transação (um Ctrl+Z desfaz a geração inteira).
* Leituras de outras threads (prévia, áudio) usam `list(dict.values())` (retrato atômico); tarefas longas (exportação, medição) trabalham num **retrato** do projeto.

## Timeline (`timeline/`)

* `geometry.py`: tempo↔pixel, faixas, retângulos — usado pela **cena** (desenho) e pelo **hit-test** (clique): o que se vê é o que se clica.
* `controller.py`: máquina de estados (IDLE, PLAYHEAD, CLIP_PRESS, MOVE, TRIM_PRESS, TRIM, BOX_PENDING, BOX, PAN, LANE_RESIZE); limiar de 4 px separa clique de arraste;
  Esc cancela sem tocar no modelo; snap (playhead, bordas, zero; Alt desliga); zoom ancorado.
* `scene.py` → lista de primitivas; `ui/timeline_widget.py` desenha com `QPainter`; `timeline/render_pil.py` desenha a mesma lista com Pillow (testes/capturas).

## Análise (`analysis/`, `ai/`)

Áudio (16 kHz, janelas de 0,25 s): energia, saltos vs. mediana causal, banda de graves (20–100 Hz, abaixo da fundamental da voz), fluxo espectral/transientes com **persistência**
(rajada ≠ explosão), planura, centroide, periodicidade (autocorrelação), modulação silábica 2,5–7 Hz → pontuações por evento (`events.py`). Imagem (8 quadros/s, 160×90, uma passada do FFmpeg,
que já grava a faixa de miniaturas): diferença global, flash, fogo, **jitter do vetor de deslocamento** (tremor ≠ panorâmica), fluxo óptico, histograma (cortes), HUD. Fala: Faster-Whisper
(palavras com tempos; filtro de alucinações) ou energia. `moments.py` gera candidatos (ação, fala, humor/reação, visual, preenchimento), mescla, pontua com bônus de concordância entre fontes,
classifica e explica. `pipeline.py` roda imagem e áudio/fala em paralelo, cacheia cada etapa e respeita o governador de recursos. `ai/context.py` pede ao Ollama ajustes de **no máximo ±15 pontos**
e categoria/motivo (validados); sem Ollama nada muda.

## Áudio (`audio/`, `media/pcm.py`)

`PcmCache` decodifica o original **uma vez, sequencialmente** (PCM 16 bits, 48 kHz) e entrega fatias por `memmap` (corrige o `audio_offset` áudio/vídeo). `AudioMixer` soma em float32 com ganho/fade/declick,
ducking opcional (detecção de voz por energia, ataque/soltura suaves, só música) e `protect_peaks` (só acima de 0,98). A prévia grava o WAV por revisão (no Windows o player trava o arquivo aberto) e a
exportação grava WAV float para o AAC — **mesmas amostras, mesmo código**.

## Exportação (`render/`)

`layout.py` (geometria única) → `graph.py` (um *filter_complex* por parte: fundo preto + camadas V1→V3, cada clipe com `-ss/-t`, `fps=round=near`, crop/scale/rotate/opacidade/fades; fades usam tempo
relativo ao clipe porque o filtro `fade` não aceita início negativo) → `exporter.py` (preflight, PCM, mix, partes com cache por hash e paralelismo opcional, união `concat -c copy`, AAC, validação,
histórico). Etiqueta BT.709 só quando tudo é HD (evita desvio de cor).

## Concorrência

Tarefas (`app/tasks.py`) são threads canceláveis; `ui/bridge.py` devolve resultados à thread principal por sinais. Processos do FFmpeg morrem ao cancelar (`CancelToken.on_cancel`). Whisper e Ollama
nunca ocupam a VRAM juntos (`hardware/gpu_gate.py`). O `Governor` cede tempo quando o PC passa dos limites configurados.
