from django.apps import AppConfig


class LayerConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "layer"
    verbose_name = "Layer Farming"

    def ready(self):
        from user import access

        from layer import registry
        from layer.services import user_access

        # Layer rules its own screens person by person. The User module is asked, never made to know Layer;
        # without its connection point nothing is registered and Layer's page does not offer personal ticks.
        register = getattr(access, "register_module_screen_rights", None)
        if register is not None:
            register(user_access.layer_codes(), user_access.screen_rights)

        # Where the ERP asks what kind of write an address is (from its last word, unless told), a Layer
        # address its screen governs by Edit is a change: Layer's Settings screens offer no Create or Delete.
        operations = getattr(access, "_PAGE_OPERATIONS", None)
        if operations is not None:
            operations.update(registry.PAGE_OPERATIONS)
