from django.contrib import admin

from layer import models as m

for model in (m.LayerBranch, m.LayerBranchAccess, m.LayerFarmAccess, m.LayerShedAccess, m.LayerFarm, m.LayerShed, m.LayerBreed, m.LayerProductionStandard,
              m.LayerFlock, m.LayerWorkflowConfig, m.LayerWorkflowPermission,
              m.LayerVaccinationSchedule, m.LayerShedSensor, m.LayerStockSettings, m.LayerCollectionRound,
              m.LayerEggGrade, m.LayerPackUnit):
    admin.site.register(model)


class ReadOnlyAdmin(admin.ModelAdmin):
    """Posted documents and the bird ledger are corrected by workflow, never
    edited in the admin."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(m.LayerChickReceipt, ReadOnlyAdmin)
admin.site.register(m.LayerPlacement, ReadOnlyAdmin)
admin.site.register(m.LayerBirdLedger, ReadOnlyAdmin)
for _doc in (m.LayerDailyRecord, m.LayerFeedConsumption, m.LayerWeightRecord, m.LayerHealthEvent,
             m.LayerStockLink, m.LayerEggCollection, m.LayerEggGrading, m.LayerEggGradingLine,
             m.LayerEggInspection, m.LayerEggPacking):
    admin.site.register(_doc, ReadOnlyAdmin)
