# Comparativo de modelos temporais: VideoMAE V2 x InternVideo2.5

## Resultado para este computador

**Não ativar InternVideo2.5-8B como modelo padrão na RTX 3070 de 8 GB.** A documentação oficial publica as medições de inferência em uma NVIDIA A800 de 80 GB e descreve uma instalação com Transformers, Decord, PyAV e FlashAttention 2. O modelo INT4 continua sendo um modelo multimodal de 8B; o benchmark publicado não comprova que ele caiba ou rode com velocidade aceitável em 8 GB no Windows.

**VideoMAE V2 ViT-B é a opção temporal mais leve entre as duas**, mas não é um assistente multimodal que explica cenas. É um backbone de reconhecimento de ações treinado em datasets como Kinetics. A avaliação oficial usa 16 quadros por clipe e reporta 81,5% top-1 em Kinetics-710 e 86,6% em Kinetics-400 para ViT-Base. Isso não garante precisão em eventos específicos de gameplay como abate, avião caindo ou acidente de carro; exige uma cabeça de classificação compatível e validação com gravações reais.

## Comparação

| Critério | VideoMAE V2 ViT-B | InternVideo2.5 Chat 8B |
|---|---|---|
| Tipo | Encoder temporal de ação | Modelo multimodal de vídeo e linguagem |
| Ponto forte | Representação temporal e classificação de ações | Entender cenas, contexto e perguntas sobre vídeo |
| Escopo | Classes do dataset de treino ou cabeça adaptada | Respostas semânticas e contexto longo |
| Custo local | Mais viável para 8 GB, dependendo dos frames e batch | Muito alto para 8 GB; referência oficial usa A800 80 GB |
| Windows | Integração PyTorch possível, mas requer adaptação e teste | Instalação oficial inclui FlashAttention 2 e dependências de vídeo; maior risco de compatibilidade |
| Uso recomendado | Detector temporal auxiliar, se validado | Pesquisa em hardware com mais VRAM |

## Decisão de arquitetura

A implementação atual usa componentes que cobrem funções distintas e cabem melhor no fluxo sequencial da RTX 3070:

1. Sinais visuais e PySceneDetect para movimento, flashes e cortes.
2. YOLO11x + ByteTrack para localizar e acompanhar aviões e veículos nos momentos candidatos.
3. BEATs iter3+ AS2M para classificar sons como tiros, explosões, fala, música e risadas.
4. Silero VAD para segmentar fala quando Whisper não está disponível.
5. Qwen3-VL Instruct para revisar quadros e Qwen3-VL Thinking apenas nos casos de baixa confiança.

Os modelos são carregados sob demanda e o bloqueio de GPU descarrega o modelo anterior antes de carregar o seguinte. Isso evita manter todos os modelos grandes na VRAM ao mesmo tempo.

VideoMAE V2 permanece como candidato a uma etapa temporal dedicada. Não foi ligado ao pipeline ainda porque é necessário escolher uma cabeça de classificação e medir desempenho em gameplay; adicionar o checkpoint sem isso seria apenas carregar pesos sem entregar a detecção solicitada. InternVideo2.5-8B fica fora do perfil padrão desta máquina por custo de memória e dependências.

## Referências oficiais

- VideoMAE V2: https://github.com/OpenGVLab/VideoMAEv2
- Artigo VideoMAE V2: https://arxiv.org/abs/2303.16727
- InternVideo2.5 Chat 8B: https://huggingface.co/OpenGVLab/InternVideo2_5_Chat_8B
- InternVideo: https://github.com/OpenGVLab/InternVideo
