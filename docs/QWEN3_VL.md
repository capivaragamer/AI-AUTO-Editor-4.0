# Qwen3-VL local — revisão visual de gameplay

## Modelos disponíveis

O catálogo oferece dois modelos GGUF executados pelo Ollama, sem enviar vídeos ou quadros para serviços externos:

- **Qwen3-VL-8B-Instruct**: primeira revisão visual dos momentos ambíguos.
- **Qwen3-VL-8B-Thinking**: segunda opinião, chamada apenas quando o Instruct retorna confiança baixa ou não apresenta evidência.

Identificadores usados pelo Ollama:

```text
hf.co/Qwen/Qwen3-VL-8B-Instruct-GGUF:Q4_K_M
hf.co/Qwen/Qwen3-VL-8B-Thinking-GGUF:Q4_K_M
```

## Uso no aplicativo

1. Abra **Modelos de IA**.
2. Baixe e selecione **Qwen3-VL 8B Instruct**.
3. Baixe e selecione **Qwen3-VL 8B Thinking**.
4. Em **Configurações → IA de contexto**, confira os dois identificadores. O aplicativo preenche os campos ao selecionar os modelos no catálogo.
5. Analise um vídeo de gameplay. A visão é usada como segunda passada; os detectores locais continuam sendo a primeira etapa.

O Instruct recebe até três quadros por momento ambíguo, com os tempos correspondentes. O Thinking só é chamado quando a primeira resposta não resolve o caso com confiança suficiente. As evidências originais de áudio e imagem são preservadas e a revisão visual fica identificada no campo de evidências.

## Memória e RTX 3070 de 8 GB

A variante Q4_K_M do modelo de linguagem ocupa aproximadamente 5,03 GB e o projetor visual FP16 aproximadamente 1,16 GB. O conjunto de pesos fica perto de 6,2 GB, antes da memória adicional de contexto e execução. Por isso, o catálogo marca esses modelos como pesados para um orçamento de 6,5 GB de VRAM.

O aplicativo usa o bloqueio de GPU para descarregar o modelo de contexto e o outro modelo visual antes de carregar o seguinte. O Ollama pode distribuir camadas entre GPU e RAM se a VRAM disponível não comportar todo o modelo. Isso evita tentar manter Whisper, Instruct e Thinking carregados juntos, mas não garante inferência 100% na GPU: a distribuição real precisa ser conferida no seu Windows com `nvidia-smi`.

**Não aumente o limite de VRAM às cegas.** Primeiro confirme a memória ocupada pela tela, o uso do Ollama e a estabilidade da análise.

## Limitações conhecidas

- A revisão visual observa quadros amostrados, não todos os frames do vídeo.
- A presença de uma arma, HUD ou clarão isolado não prova um abate ou tiroteio; o prompt exige evidência visual e permite manter a classificação original.
- Música, falas e sinais acústicos continuam sendo tratados pela análise de áudio; Qwen3-VL não substitui BEATs nem o detector de áudio.
- A integração precisa ser validada com vídeos reais de GTA, Battlefield e Call of Duty na RTX 3070. Os testes automatizados simulam o Ollama e não comprovam qualidade perceptiva do modelo.

## Referências dos pesos

- [Qwen3-VL-8B-Instruct-GGUF](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct-GGUF)
- [Qwen3-VL-8B-Thinking-GGUF](https://huggingface.co/Qwen/Qwen3-VL-8B-Thinking-GGUF)
