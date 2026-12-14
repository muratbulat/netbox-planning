__all__ = ("NoModelDocsMixin",)


class NoModelDocsMixin:
    """
    NetBoxFeatureSet.docs_url points at NetBox's bundled model documentation
    (/static/docs/models/<app>/<model>/), which does not exist for plugins; the edit form's
    Help button would lead to a 404 (M1 browser verification, D3). No URL hides the button.
    """

    docs_url = None
