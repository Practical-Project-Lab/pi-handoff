"""Supplied historical records. No live RAG transport is implied."""
def load_history(request, packet, limits):
    if request.history_mode == "agentmem":
        from .agentmem import load_agentmem
        load_agentmem(request, packet, limits)
    else:
        from .export import load_export
        load_export(request, packet, limits)
