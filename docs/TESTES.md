# Testes — o que foi executado e o resultado

Executados neste ambiente (Linux, 1 núcleo, sem GPU, FFmpeg 6.1 real, sem PySide6) com `python -m unittest discover -s tests -t .`.
**147 testes, todos passando, em duas rodadas consecutivas** (~90 s).

| Suíte | Testes | O que prova |
|---|---:|---|
| `test_model_ops` | 19 | Inserir/mover/aparar/dividir/excluir/duplicar/velocidade/separar áudio; limites (1 quadro, fim do arquivo); faixa magnética; faixa bloqueada; **500 operações aleatórias** mantendo as invariantes, com *desfazer tudo = estado inicial* e *refazer tudo = estado final* |
| `test_persistence` | 7 | Salvar/abrir sem perdas, gravação atômica, rotação de backups, **recuperação de arquivo danificado**, autosave em segundo plano, recentes |
| `test_history` | 10 | Aritmética de intervalos (corte deslocado continua sendo "repetido"), SQLite persistente, identidade por conteúdo, partes livres, excluir exportação libera partes |
| `test_media` | 12 | ffprobe de vídeo/imagem/áudio, arquivo inválido com mensagem clara, impressão digital estável a renomear, importação com duplicados, miniatura não-preta, waveform real, faixa de quadros, proxy CFR sem áudio, progresso real e **cancelamento que mata o FFmpeg** |
| `test_hardware` | 7 | Detecção honesta sem GPU, **NVENC só vale se uma codificação real passar**, telemetria nunca inventa sensores, perfil Turbo respeita limites, governador, trava de GPU |
| `test_analysis` | 13 | Eventos de áudio em tempos conhecidos (explosão, rajada, colisão, grito, risada, fala) **sem confundir música constante/conversa com ação**; imagem; pipeline completo; cache; Whisper falso; alucinações; Ollama falso (limites e categorias inventadas); vídeo sem áudio; nenhum trecho inacessível |
| `test_montage` | 18 | Duração respeitada, diversidade/espalhamento, estilos, sem sobreposição, histórico + recorte do livre, **truque do deslocamento bloqueado**, partes inéditas ≠ anterior e ≠ histórico, escassez pede decisão (nunca reutiliza em silêncio), fixados/descartados, ordem com ritmo, cortes que não partem palavra nem ação, aplicar na timeline em uma transação |
| `test_audio` | 11 | Voz original **idêntica ao cache PCM** (diferença < 5e-5) e sincronia de 0 amostras, divisão sem estalo, volume/fades/soma, ducking suave −12 dB só sob a voz, proteção de picos só quando necessário (bit-a-bit idêntico abaixo), mudo/solo, velocidade preserva o tom, WAV float sem perdas, offset áudio/vídeo |
| `test_export` | 15 | **Todos os quadros** do arquivo = o que a timeline manda; áudio em sincronia (lag ≤ 2 amostras); overlays (vídeo/imagem/texto) com tempo exato; **curva do fade** correta atravessando fronteiras de partes; fps/resolução; barras pretas; buraco/velocidade; faixas ocultas; NVENC ausente e NVENC "listado mas falha" → CPU com aviso; cache de partes; **cancelamento sem arquivo parcial nem histórico**; validação pega arquivo truncado; histórico só após sucesso |
| `test_preview` | 7 | Fonte de quadros exata (sequencial/salto), proxy, **prévia = exportação quadro a quadro** (inclui rotação, opacidade, recorte, fades, texto, sinal da rotação por IoU), ordem/cortes/faixas ocultas, renderizador assíncrono (último pedido vence), áudio de prévia pelo mesmo mixer |
| `test_timeline` | 25 | Clique seleciona o clipe certo; hit-test = desenho; arraste reordena em **um** passo de desfazer; prévia do arraste = resultado; limiar de clique; Esc cancela; snap (e Alt); trocar de faixa; grupo rígido; faixa bloqueada; aparar com limites; régua/playhead; zoom ancorado; rolagem; botão do meio; ferramenta de corte; atalhos; seleção por área; botões do cabeçalho; menu de contexto; **900 eventos aleatórios** de mouse/teclado/roda/desfazer sem quebrar o modelo |
| `test_e2e` | 1 | **Fluxo completo do produto** com FFmpeg real: importar → preparar → analisar → montar → editar à mão → exportar (validado) → histórico → partes inéditas (nada repete) → exportar → escassez exige decisão → reabrir |
| `test_ui_smoke` | 2 | Interface com **Qt simulado**: constrói a janela e roda todos os manipuladores com dados reais (importar/analisar/montar automáticos, propriedades, mouse, painéis, prévia, **exportação real**, configurações, projeto); linter de nomes indefinidos em todos os pacotes |

Ferramentas de verificação: `tests/lint_names.py` (AST; **provado** detectando nome indefinido, escopo de classe e import inexistente plantados), `tests/qt_stub/` (stub com estado e sinais reais),
`tests/synth.py` (vídeos com número de quadro codificado em blocos 8×8 e eventos sonoros sintéticos).

## Defeitos reais encontrados pelos testes (e corrigidos)

Cortes de áudio decodificados "a frio" divergiam do decode sequencial (→ cache PCM) · tremor falso por panorâmica de câmera (→ jitter do vetor) · fundamental da voz virava "estrondo" · explosão rotulada como tiros (→ persistência) ·
Whisper pulado quando as características vinham do cache · respiro de corte caindo dentro da próxima palavra · **refinamento de corte invadindo trecho já exportado** · clipe fixado já exportado reaparecendo em "partes inéditas" ·
filtro `fade` com início negativo nas fronteiras de partes · etiqueta BT.709 deslocando cores · duplicar na faixa magnética saía na ordem errada · fades combinados passavam da duração · `None + texto` num `setText` ·
exportação lendo o projeto de outra thread · arrasto da biblioteca removendo itens (revisão do Qt) · dois testes de cancelamento dependentes de relógio (agora determinísticos).

## O que NÃO foi executado

Qt real (execute `DIAGNOSTICO.bat`), Windows/PyInstaller/instalador, NVENC/GPU, Faster-Whisper real, Ollama/Qwen real, gameplay real, reprodução de áudio pelo `QMediaPlayer`.
