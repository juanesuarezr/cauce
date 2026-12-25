from drf_spectacular.openapi import AutoSchema
from drf_spectacular.types import OpenApiTypes


class Schema(AutoSchema):
    """Views without a serializer are documented as a plain JSON object instead of a guess."""

    def _plain(self):
        return not hasattr(self.view, "get_serializer") and not hasattr(self.view, "serializer_class")

    def get_request_serializer(self):
        return OpenApiTypes.OBJECT if self._plain() else super().get_request_serializer()

    def get_response_serializers(self):
        return OpenApiTypes.OBJECT if self._plain() else super().get_response_serializers()
