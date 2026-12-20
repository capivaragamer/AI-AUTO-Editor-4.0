"""Erros com mensagem compreensível para o usuário (detalhe técnico vai para o log)."""


class AppError(Exception):
    """Erro esperado: `message` é mostrada ao usuário; `detail` vai para o log/caixa de detalhes."""

    def __init__(self, message: str, detail: str = ""):
        super().__init__(message)
        self.message = message
        self.detail = detail


class MediaError(AppError):
    pass


class ProjectError(AppError):
    pass


class ExportError(AppError):
    pass


class DependencyError(AppError):
    """Falta FFmpeg, modelo, etc."""
