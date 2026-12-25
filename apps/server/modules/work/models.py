from core.models import OrgModel, User
from django.db import models


class TaskRun(OrgModel):
    STATES = [
        ("review", "Por revisar"),
        ("missing", "Falta información"),
        ("ready", "Lista para revisar"),
        ("approval", "Esperando aprobación"),
        ("progress", "En proceso"),
        ("waiting", "Esperando respuesta"),
        ("resolved", "Resuelta"),
        ("blocked", "Bloqueada"),
        ("not_applicable", "No aplica"),
    ]
    definition = models.CharField(max_length=8)
    definition_version = models.CharField(max_length=20)
    period = models.CharField("Periodo", max_length=20)
    episode = models.PositiveSmallIntegerField(default=1)
    state = models.CharField("Estado", max_length=16, choices=STATES, default="review")
    due_date = models.DateField("Fecha objetivo", null=True, blank=True)
    findings = models.JSONField(default=list)
    count = models.PositiveIntegerField(default=0)
    examined = models.PositiveIntegerField(default=0)
    impact = models.CharField(max_length=30, default="0.00")
    last_checked = models.DateTimeField(null=True)
    assigned_to = models.ForeignKey(
        User, models.SET_NULL, null=True, blank=True, related_name="+", verbose_name="Responsable"
    )
    decision = models.CharField("Conclusión", max_length=1000, blank=True)
    decided_by = models.ForeignKey(User, models.SET_NULL, null=True, related_name="+", verbose_name="Decidió")
    decided_at = models.DateTimeField(null=True)
    auto = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["org", "definition", "period", "episode"], name="one_task_per_period")
        ]
        indexes = [models.Index(fields=["org", "state"])]

    def __str__(self):
        return f"{self.definition} · {self.period}"


class AutomationRule(OrgModel):
    STATES = [("draft", "Borrador"), ("active", "Activa"), ("paused", "En pausa")]
    name = models.CharField("Nombre", max_length=160)
    trigger = models.CharField("Cuando ocurra", max_length=40)
    # [{"field": "total", "op": "gt", "value": "1000000"}]
    conditions = models.JSONField("Si se cumple", default=list, blank=True)
    action = models.CharField("Haz esto", max_length=40)
    params = models.JSONField("Detalles", default=dict, blank=True)
    approval_role = models.CharField("Pide aprobación a", max_length=30, blank=True)
    on_error = models.CharField(
        "En caso de error",
        max_length=20,
        choices=[("task", "Crear un pendiente"), ("pause", "Pausar la regla")],
        default="task",
    )
    status = models.CharField("Estado", max_length=10, choices=STATES, default="draft")
    number = models.PositiveSmallIntegerField("Versión", default=1)
    builtin = models.BooleanField("Incluida con Cauce", default=False)
    search_fields = ("name",)

    def __str__(self):
        return self.name


class AutomationLog(models.Model):
    rule = models.ForeignKey(AutomationRule, models.CASCADE, related_name="logs")
    rule_number = models.PositiveSmallIntegerField()
    event = models.CharField(max_length=60)
    job = models.ForeignKey("core.Job", models.CASCADE, null=True)
    model = models.CharField(max_length=60)
    object_id = models.UUIDField()
    label = models.CharField(max_length=300)
    state = models.CharField(max_length=10)  # done | exception | skipped | held | failed
    result = models.CharField(max_length=500)
    data = models.JSONField(default=dict)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["rule", "job"], name="one_run_per_event")]


class Alert(OrgModel):
    """Exception raised by an automation that a person must look at."""

    title = models.CharField("Qué pasó", max_length=300)
    model = models.CharField(max_length=60)
    object_id = models.UUIDField()
    cause = models.CharField(max_length=60)
    role = models.CharField(max_length=30, blank=True)
    done = models.BooleanField("Atendida", default=False)
    note = models.CharField("Cómo se resolvió", max_length=300, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["org", "model", "object_id", "cause"],
                condition=models.Q(done=False),
                name="one_open_alert_per_cause",
            )
        ]

    def __str__(self):
        return self.title
