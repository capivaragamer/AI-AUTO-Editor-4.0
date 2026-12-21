# Auditoria arquitetural — 2026-12-21

## Base examinada
- Repositorio: `capivaragamer/AI-AUTO-Editor-4.0`
- Branch: `rebuild/clean-room`
- Commit: `29e0d08077a1a4fb660c460690a79af5dd9086a7`
- CI Windows: workflow `Clean-room Windows validation`, 72 testes aprovados.

## Resumo
A arvore clean-room contem componentes reais de edicao, renderizacao e adaptadores de IA. O principal problema nao e duplicacao de arquivos: e a ausencia de uma orquestracao que conecte os adaptadores ao fluxo do usuario.

## Fluxo atual e pontos de interrupcao
1. Importacao: `MainWindow` usa `MediaLibrary`, `ProjectStore` e `ffprobe`. **Conectado.**
2. Edicao: `Editor` e `TimelineWidget` executam comandos e atualizam timeline. **Conectado.**
3. Preview/export: `MainWindow` chama `ExportWorker` e `FFmpegExporter`. **Conectado e coberto por CI com midia sintetica.**
4. Analise de audio: `AudioAnalysisService` agrega extração, Silero VAD, Faster-Whisper e BEATs. **Implementado como servico, nao chamado por MainWindow.**
5. Analise visual: `YOLODetector` suporta predict/track. **Adaptador isolado; falta amostragem de frames e conversao para Evidence.**
6. Fusao: `EventScorer` combina Evidence. **Implementado, mas sem receber resultados do pipeline da UI.**
7. Montagem: `MontageService` usa scorer, builder e historico. **Implementado isoladamente, nao conectado a UI.**
8. Projeto/timeline: `MontageDraft.to_project()` produz projeto editavel. **Conversao existe, falta acao na interface para executar e carregar o resultado.**

## Compatibilidade dos modelos e risco de VRAM
- BEATs usa PyTorch/torchaudio e checkpoint AudioSet fine-tuned; exige pesos locais.
- Silero VAD usa PyTorch/torchaudio; dependencia estava ausente do extra `[ai]` e foi adicionada.
- Faster-Whisper usa CTranslate2; a disponibilidade CUDA depende da instalacao correta do runtime e DLLs compatíveis.
- YOLO11/Ultralytics usa PyTorch e pesos locais; ByteTrack e opcional via tracker.
- Os adaptadores possuem verificacoes individuais de VRAM, mas nao compartilham um gerenciador global. Portanto, limites locais nao impedem que dois modelos mantenham memoria ocupada simultaneamente.
- A sequencia atual do AudioAnalysisService executa VAD, Whisper e BEATs; nao existe garantia de descarregamento do Whisper antes de carregar BEATs. Este ponto deve ser resolvido pelo orquestrador, nao por flags espalhadas em cada adaptador.
- Nao existe integracao de Qwen3-VL, VideoMAE ou leitura de HUD/kill-feed neste estado. Nao anunciar estes modelos como parte funcional do app.

## Qualidade da evidencia e falsos positivos
O scorer ja evita tratar fala generica e musica como acao e tem testes para tela de loading/menu. Porem, BEATs pode produzir classes de fala/musica e eventos acusticos; os resultados so se tornam confiaveis quando correlacionados com evidencia visual e avaliados em gameplay real. YOLO reconhecer aviao/carro/arma nao prova queda, colisao ou kill. A proxima etapa visual deve modelar mudanca temporal/trajetoria e contexto, nao promover deteccao isolada a evento final.

## Dependencias
O extra `[ai]` incluia torch, torchaudio, transformers, faster-whisper e ultralytics, mas nao `silero-vad`, apesar de `vad.py` importar `silero_vad`. Foi corrigido para incluir `silero-vad>=5.1,<6`. A instalacao CUDA de PyTorch/CTranslate2 ainda precisa ser validada no Windows de destino.

## Escopo real dos testes
A CI Windows executou 72 testes e todos passaram. O teste de export usa video/audio sinteticos. Testes de adaptadores usam stubs/fakes e verificam contratos, mapeamento e fallback. Isso valida estrutura e comportamento simulado, nao pesos reais, download OneDrive, CUDA, NVENC fisico, codecs dos videos OBS nem qualidade de classificacao em jogos.

## Decisao
Nao substituir `main`. Proxima entrega deve ser o orquestrador e a integracao ponta a ponta, acompanhados de testes de cancelamento, liberacao de memoria, evidencias combinadas e criacao de projeto editavel. Depois, validar modelos reais na RTX 3070.
