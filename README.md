# AI AUTO EDITOR 4.0 — Capivara Sulista

Editor de vídeo inteligente para Windows, reconstruído do zero: a IA analisa seus vídeos (ação, falas, humor, eventos — **mesmo sem ninguém falando**),
monta sozinha um vídeo de ~5 minutos sem repetir o que você já publicou, e você edita tudo à mão numa timeline de verdade, com prévia e exportação
com NVENC.

> **Leia a seção [O que foi e o que NÃO foi verificado](#o-que-foi-e-o-que-não-foi-verificado).** Este código foi desenvolvido e testado num ambiente
> A suíte automatizada mais recente executou **170 testes no Windows, com Python 3.12 e FFmpeg**, todos aprovados em 20/12/2026.
> Isso valida os testes de lógica e integração automatizada; não comprova ainda desempenho na RTX 3070, precisão em gameplay real ou qualidade
> de reprodução em todos os equipamentos. O pipeline de CI também foi ampliado para compilar o executável Windows e executar o autoteste com Qt real.

---

## 1. Como obter e abrir o programa

O aplicativo final é um executável Windows. Ele precisa ser gerado **no Windows** (o PyInstaller não gera `.exe` a partir do Linux):

1. Instale o **Python 3.12 (64 bits)** de python.org (marque *Add py launcher*).
2. Dê dois cliques em **`GERAR_EXECUTAVEL.bat`**. Ele cria o ambiente, instala as dependências, baixa o FFmpeg (com NVENC) verificando o SHA-256,
   **roda os testes**, gera `dist\AIAutoEditor\AIAutoEditor.exe`, copia o FFmpeg para dentro, roda o autoteste do executável e cria o `.zip` portátil
   (e o instalador `AIAutoEditor-Setup-4.0.0.exe`, se o Inno Setup 6 estiver instalado).
3. Abra **`dist\AIAutoEditor\AIAutoEditor.exe`** (ou instale pelo Setup). Não precisa de Python, terminal nem comandos.

Atalhos para quem quer só testar a partir do código: `EXECUTAR_DO_CODIGO.bat` (modo desenvolvimento) e **`DIAGNOSTICO.bat`** (autoteste com Qt real:
desenha todos os ícones, constrói a janela, usa mouse/teclado reais via QTest, importa/analisa/monta/exporta e salva capturas de tela de cada página;
relatório em `%APPDATA%\AIAutoEditor\logs\autoteste_relatorio.txt`).

Para a **transcrição na GPU** (RTX 3070) o `requirements-gpu.txt` instala cuBLAS/cuDNN. Para a **IA de contexto** instale o [Ollama](https://ollama.com) e rode
`ollama pull qwen2.5:7b` (ou baixe pela aba *Modelos*). Sem Whisper/Ollama o programa continua funcionando (veja a seção de recursos).

## 2. Visão geral (o que cada área faz)

| Área | O que tem |
|---|---|
| **Início** | Novo/abrir projeto, importar vídeo, **iniciar edição automática**, recentes, tarefas em andamento, status real do sistema |
| **Edição IA** | Biblioteca + prévia + timeline + painel por modo: *Análise IA · Montagem Automática · Editor Manual · Prévia · Áudio · Efeitos e Overlays · Exportar* |
| **Biblioteca de Mídia** | Vídeos, imagens, músicas, áudios, efeitos; miniaturas, metadados, busca, ordenação, arrastar para a timeline |
| **Projetos** | Recentes, salvar/salvar como, backups por versão, autosave |
| **Modelos** | Whisper e Ollama: instalar, em uso, VRAM/disco, compatibilidade; verificação do sistema |
| **Exportação** | Presets, qualidade, NVENC/CPU, progresso real com ETA, cancelar, validação, histórico de exportações |
| **Configurações** | Interface, desempenho/Turbo, IA, áudio, exportação, cache, proxy, hardware, atalhos editáveis, pastas, autosave |

Fluxo típico: **importar** → a IA **analisa** sozinha → **monta** ~5 min → você ajusta cortes/áudio/overlays → **exporta**. Na próxima vez,
**GERAR NOVO VÍDEO — PARTES INÉDITAS** monta outro vídeo só com o que ainda não saiu.

## 3. Recursos principais e como funcionam de verdade

* **Análise por vários sinais** (`analysis/`): áudio (explosões, tiros, impactos, saltos de volume, risadas, gritos — por graves dominantes, densidade e *persistência*
  de transientes, ruído, periodicidade de voz, modulação silábica, tudo relativo ao "normal" local, então música constante não vira ação), imagem
  (movimento, flashes, cor de fogo, **tremor** medido como oscilação do deslocamento, cortes de cena, atividade na HUD) e fala (Faster-Whisper com
  palavras e tempos; sem ele, detecção por energia). Cada momento tem início, fim, nota, categoria, tipo de evento, evidências de áudio/imagem/fala,
  confiança, relevância, contexto e **o motivo da recomendação**. Nada é escondido: momentos fracos aparecem na lista e podem ser usados.
* **Montagem** (`ai/montage.py`): utilidade com **diversidade** (categorias, cobertura do vídeo todo, sem acontecimentos repetidos), estilos de corte,
  ordem cronológica ou com ritmo, cortes que **não partem palavra nem ação no meio** (`ai/boundaries.py`) e ajuste fino à duração pedida.
* **Partes inéditas** (`history/`): o histórico (SQLite, separado do cache) guarda os trechos **reais** de cada vídeo exportado, identificados pelo
  *conteúdo* do arquivo (renomear/mover não perde nada). A comparação usa **tolerância e sobreposição** — deslocar o corte alguns segundos não engana.
  Cada momento parcialmente usado é **recortado ao que sobrou livre**; o refinamento dos cortes **nunca invade** o já usado (defeito que o teste de ponta a ponta
  pegou e foi corrigido); clipes fixados que já foram exportados são liberados com aviso. Se faltar material inédito, **nunca reutiliza em silêncio**: mostra
  quanto há e deixa você decidir.
* **Editor manual** (`timeline/`, `editor/`): 6 faixas (V3/V2/V1/A1/A2/A3, mais as que você criar), faixa principal **magnética**, arrastar/aparar/dividir/
  duplicar/excluir, snap, zoom ancorado no cursor, rolagem, waveform real, miniaturas, bloquear/ocultar/silenciar/solo, desfazer/refazer **exatos**,
  seleção múltipla e por área, ferramenta de corte, menu de contexto, atalhos configuráveis. A timeline é puro código sem Qt (mesma geometria desenhada
  e clicada), o arraste usa uma **simulação** da operação — o fantasma é exatamente o que será aplicado, e soltar vale **um** Ctrl+Z.
* **Modelo único** (`editor/model.py`): a IA, a timeline, a prévia, o painel de propriedades e o exportador leem/escrevem o **mesmo** projeto.
* **Áudio** (`audio/`, `media/pcm.py`): o original passa **sem nenhum filtro** (sem redução de ruído, compressão, EQ, pitch). O áudio é decodificado **uma vez**
  para um cache PCM e a prévia e a exportação **fatiam esse mesmo cache** — prévia e arquivo final têm as mesmas amostras. Mixagem em float, posições em
  amostras, micro-fade de 4 ms só onde dois pontos diferentes do original se encontram, proteção de picos que **só atua acima de 0 dBFS** (abaixo disso a
  saída é idêntica à entrada), ducking opcional e suave. *Motivo do cache PCM:* medimos que o seek de entrada do FFmpeg em AAC pode alterar trechos ruidosos
  (~−17 dB); a decodificação sequencial é exata.
* **Prévia** (`preview/`): compositor que lê o modelo e usa a **mesma geometria** da exportação (testado quadro a quadro contra o arquivo exportado),
  proxy automático, renderização assíncrona em que o último pedido vence, monitor de fonte para ver um momento do original.
* **Exportação** (`render/`): grafo de filtros do FFmpeg gerado do modelo, vídeo em **partes de ~20 s** (memória baixa mesmo com centenas de cortes, cache por parte,
  cancelamento real), união sem recodificar, áudio AAC, **NVENC só se um teste real de codificação passar** (senão CPU, com aviso; se o NVENC falhar no meio,
  refaz tudo na CPU), e **verificação do arquivo final** (quadros, duração, resolução, áudio, decodifica início e fim) antes de dizer "concluído".
  A exportação trabalha num **retrato** do projeto: editar durante a exportação não a afeta.
* **Modo Turbo** (`hardware/tuning.py`): perfil que escolhe threads do FFmpeg, análises e partes de exportação paralelas e modelo do Whisper conforme CPU/RAM/VRAM,
  respeitando limites configuráveis; um **governador** faz as tarefas desacelerarem se o PC passar do limite (o computador continua utilizável).
* **Telemetria** (`hardware/monitor.py`): CPU, RAM, GPU, VRAM, temperatura, uso do encoder — leituras reais (NVML/psutil); sensor indisponível mostra "—".
* **Projetos**: `.aae` (JSON versionado), gravação **atômica**, backups com rotação, recuperação de arquivo danificado, autosave em segundo plano.
  Os arquivos de mídia originais **nunca** são modificados.

## 4. Estrutura do código

```
main.py                    entrada (--selftest, --version)
app/        núcleo: caminhos, configurações, tarefas canceláveis, log, AppContext (liga tudo, sem Qt)
editor/     modelo único, operações de edição, undo/redo por transações, montagem→timeline
timeline/   geometria, hit-test, controlador do mouse/teclado, cena de desenho (sem Qt)
media/      FFmpeg, probe, importação, miniaturas, waveform, proxy, cache PCM
analysis/   sinais de áudio/imagem, fala, fusão em momentos, orquestrador com cache
ai/         Ollama, contexto, seleção da montagem, limites de corte, catálogo de modelos
history/    histórico persistente de partes usadas (SQLite) e aritmética de intervalos
audio/      mixer, ducking, proteção de picos
preview/    fonte de quadros, compositor, renderização assíncrona, áudio de prévia
render/     geometria compartilhada, grafo de filtros, exportador em partes, encoders, validação
hardware/   detecção (NVENC testado de verdade), telemetria, Turbo, trava de GPU
projects/   salvar/abrir, autosave, recentes      cache/  cache gerenciado
ui/         interface PySide6 (fina: toda a lógica está nos módulos acima)
tests/      suíte automatizada + stub do Qt + linter      installer/  build do .exe, instalador, spec
resources/  fontes Inter, mascotes originais (e recortes com transparência), ícones, splash
docs/       ARQUITETURA.md, TESTES.md, referência da interface, captura da timeline
```
Detalhes em [`docs/ARQUITETURA.md`](docs/ARQUITETURA.md). Identidade visual: os mascotes e a claquete são os **arquivos originais** da Capivara Sulista
(em `resources/original/`); os recortes sem fundo foram feitos por remoção do fundo azul-marinho ligado à borda, sem redesenhar nada.

## 5. O que foi e o que NÃO foi verificado

**Suíte automatizada:** 170 testes aprovados no GitHub Actions em Windows, Python 3.12 e FFmpeg (execução de 20/12/2026). Os testes cobrem o núcleo e os fluxos
automatizados com vídeos/áudios sintéticos. A próxima etapa do workflow compila o executável empacotado e executa o autoteste Qt real; esse resultado deve ser
consultado no próprio Actions antes de distribuir o ZIP. Entre eles: 500 operações aleatórias de edição com desfazer/refazer exatos;
900 eventos aleatórios de mouse/teclado na timeline sem nunca quebrar o modelo; exportação conferida **quadro a quadro**, com áudio em sincronia (lag de 0 amostras),
overlays/fades/rotação/recorte batendo com a prévia, fades atravessando fronteiras de partes, fallback de GPU, cancelamento sem deixar arquivo parcial; o
fluxo completo (importar → analisar → montar → editar → exportar → histórico → partes inéditas → escassez pede decisão → reabrir).

**Verificado só de forma indireta:** a interface Qt (≈5 mil linhas). Foi checada por (a) um linter por AST que acha nomes indefinidos/imports inexistentes (e que provamos
detectar erros plantados), (b) um **stub do Qt** que constrói a janela inteira e executa os manipuladores com dados reais — inclusive importar, analisar, montar
e **exportar de verdade** pela página de exportação — e (c) revisão manual dos pontos em que o PySide6 real é mais exigente (floats vs inteiros, arrasto que
remove itens, assinaturas de menu). O stub **não** prova que cada nome/assinatura da API do Qt esteja certo, nem a aparência. **Isso só o `DIAGNOSTICO.bat` prova**; rode-o
primeiro e, se algo falhar, o relatório traz o traceback.

**NÃO testado (impossível neste ambiente) e portanto sem qualquer afirmação de que funciona:**
* Execução no **Windows 11** / geração do `.exe` / instalador (scripts escritos com cuidado, nunca executados).
* **NVENC** e a GPU RTX 3070 (a sonda e o fallback foram testados, inclusive "NVENC listado mas falhando"; a codificação por GPU em si, não).
* **Faster-Whisper real** (testado com um modelo falso injetado, o cache, o filtro de alucinações e o fallback por energia) e **Ollama/Qwen real** (testado contra um servidor HTTP falso
  que devolve JSON, incluindo ajustes fora do limite e categorias inventadas).
* Reprodução de áudio da prévia pelo `QMediaPlayer`, aparência final em tela, desempenho em **vídeos de gameplay reais**.

**Calibração:** os detectores foram afinados com sons/imagens sintéticos (explosão, rajada, colisão, fala, risada, grito). Gameplay real (Battlefield, CoD, GTA) tem mistura muito
mais densa; espere ajustar *Sensibilidade* e *Foco* (Configurações → IA) nas primeiras análises. Isso é uma limitação honesta, não um recurso pronto.

## 6. Limitações conhecidas (e decisões)

* Interface em **português (Brasil)** apenas (a opção de idioma existe, mas só há um idioma).
* Usa o **primeiro fluxo de áudio** de cada arquivo (gravações do OBS com várias trilhas: a primeira é usada).
* Vídeo **HDR** sai como SDR sem mapeamento de tons (aviso na exportação). Fontes sem etiqueta de cor e fora de BT.709 podem ter pequeno desvio de cor.
* Sem transições entre clipes além de **fade** de entrada/saída (cortes secos por padrão); volume por **clipe** (não há ganho por faixa).
* Texto é renderizado pelo Pillow em PNG (acentos corretos; fonte Inter incluída); sem animações de texto.
* **PyTorch não é usado**: o Faster-Whisper roda sobre o CTranslate2 (menor, mais estável, sem dependência de CUDA do PyTorch).
* A prévia usa OpenCV; fontes que ele não abre caem para um quadro via FFmpeg (mais lento). O proxy resolve para 4K/HEVC/VFR.
* Projetos do app antigo (v3) não são importados: a v3 foi usada como referência de funcionalidades, não como base.

## 7. Resolução de problemas

* *"Não encontrei o ffmpeg"* — use o executável gerado (já traz o FFmpeg) ou coloque `ffmpeg.exe`/`ffprobe.exe` em `installer\ffmpeg\` (ou aponte a pasta em Configurações → Hardware).
* *Transcrição lenta / "sem texto"* — instale `faster-whisper` e `requirements-gpu.txt`; confira a aba **Modelos**.
* *A exportação não usa a GPU* — Configurações → Hardware mostra se o NVENC passou no teste real; atualize o driver NVIDIA.
* *Algo estranho* — `%APPDATA%\AIAutoEditor\logs\app.log`, e rode `DIAGNOSTICO.bat`.

Dados do usuário (projetos, cache, histórico, modelos, logs): `%APPDATA%\AIAutoEditor\` — o histórico de partes usadas fica em `history\usage.db` e **não** é apagado ao limpar o cache.
