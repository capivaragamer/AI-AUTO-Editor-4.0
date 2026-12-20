# IA local avançada no Windows

## Instalação

1. Abra a pasta do projeto.
2. Execute INSTALAR_IA_GPU.bat como usuário normal.
3. Aguarde a instalação de PyTorch/TorchAudio CUDA 12.8 e das dependências extras.
4. Abra o aplicativo e use a aba **Modelos** para baixar BEATs e YOLO11x.
5. Ative os componentes desejados em **Configurações > Análise**.

O instalador usa a pasta .venv-build. Se ela não existir, cria o ambiente e instala também as dependências normais do aplicativo. O download do PyTorch é grande. O instalador verifica se o PyTorch detecta a GPU NVIDIA no final.

Para gerar o executável com esses componentes incluídos, execute INSTALAR_IA_GPU.bat primeiro e depois GERAR_EXECUTAVEL.bat. Sem a instalação avançada, o build continua podendo gerar a versão básica, sem empacotar PyTorch/YOLO/BEATs.

## Componentes

- **BEATs iter3+ AS2M cpt2:** classifica janelas de áudio e fornece probabilidades de tiros, explosões, fala, música, risadas, impactos e veículos. O checkpoint é validado por SHA-256 após o download.
- **Silero VAD:** cria intervalos de fala quando Whisper não está disponível. Executa em CPU para não disputar VRAM com os modelos visuais.
- **PySceneDetect AdaptiveDetector:** adiciona cortes de cena à análise visual existente.
- **YOLO11x + ByteTrack:** rastreia aviões e veículos nos quadros de momentos candidatos; movimento descendente de avião e proximidade de veículos são evidências para revisão, não decisões automáticas de colisão.
- **Qwen3-VL Instruct/Thinking:** revisão semântica dos momentos ambíguos. Thinking é usado como segunda opinião apenas quando configurado.

## Uso de VRAM

Os modelos pesados não devem permanecer carregados ao mesmo tempo. O GpuGate coordena os proprietários de GPU e descarrega BEATs, YOLO e os clientes Ollama antes de entregar a GPU ao próximo componente. Silero VAD roda em CPU. Se BEATs ou YOLO não couberem na VRAM disponível, o código tenta fallback para CPU em vez de encerrar a análise.

## Fallbacks

Se uma dependência ou checkpoint não estiver disponível, o pipeline mantém a análise anterior:
- sem BEATs: heurísticas acústicas existentes;
- sem Silero: segmentação por energia;
- sem PySceneDetect: cortes visuais existentes;
- sem YOLO: evidências de movimento/cortes existentes;
- sem Qwen/Ollama: pontuação tradicional e controle manual continuam disponíveis.

## Observações

- A instalação das dependências não baixa automaticamente todos os pesos. BEATs e YOLO11x são baixados pela aba Modelos.
- A qualidade de detecção de eventos específicos de jogos precisa ser validada com capturas reais de GTA, Battlefield e Call of Duty. COCO/AudioSet são modelos gerais, não datasets específicos de gameplay.
- O YOLO11x é distribuído pela Ultralytics sob AGPL-3.0. Antes de redistribuir comercialmente um executável que o inclua, revise os termos de licença aplicáveis: https://github.com/ultralytics/ultralytics
- A comparação entre VideoMAE V2 e InternVideo2.5 está em [VIDEO_MODEL_COMPARISON.md](VIDEO_MODEL_COMPARISON.md).
