"""Version 1 local UI messages. Handlers validate method-specific parameters."""

from collections.abc import Callable, Mapping

METHODS = frozenset({
    "timeline", "summary", "app", "sessions", "catalog", "edit",
    "conflicts", "resolve", "sync", "settings", "rebuild", "status", "updates",
})


class ContractError(Exception):
    """An expected handler error whose message is safe to show in the UI."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class Contract:
    def __init__(self, handlers: Mapping[str, Callable[[dict], object]]):
        self._handlers = dict(handlers)

    def dispatch(self, request: dict) -> dict:
        request_id = request.get("id") if isinstance(request, dict) else None

        def error(code: str, message: str) -> dict:
            return {"id": request_id, "error": {"code": code, "message": message}}

        # bool is an int subclass. IDs must also round-trip through JavaScript.
        if type(request_id) is not int or not 0 <= request_id < 2**53:
            request_id = None
            return error("invalid_request", "Некорректный идентификатор запроса")
        if request.keys() != {"id", "v", "method", "params"}:
            return error("invalid_request", "Некорректный состав запроса")
        if type(request["v"]) is not int or request["v"] != 1:
            return error("unsupported_version", "Неподдерживаемая версия протокола")
        method = request["method"]
        if not isinstance(method, str) or not isinstance(request["params"], dict):
            return error("invalid_request", "Некорректный метод или параметры")
        if method not in METHODS:
            return error("unknown_method", "Неизвестный метод")
        handler = self._handlers.get(method)
        if handler is None:
            return error("unavailable", "Метод недоступен")
        try:
            return {"id": request_id, "result": handler(request["params"])}
        except ContractError as exc:
            return error(exc.code, str(exc))
        except Exception:
            return error("internal_error", "Не удалось выполнить запрос")
