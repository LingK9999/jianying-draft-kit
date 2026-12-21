"""Jianying native draft operations."""
from .draft_io import Draft, Conflict
from .analysis import analyze
from .batch import execute, inspect_project

def translate_project(project, queries=None, *, timeline=None, inside=(), revision=None):
    """Read compact views of a single saved timeline. Query times are seconds."""
    from .translate import translate_project as query
    return query(project, queries, timeline=timeline, inside=inside, revision=revision)


def preview_project(*args,**kwargs):
    """Render saved or proposed composite frames without launching the editor."""
    from .preview import preview_project as render
    return render(*args,**kwargs)


__all__ = ['translate_project','preview_project','Draft','Conflict','analyze','execute','inspect_project']
