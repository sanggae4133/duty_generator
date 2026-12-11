from datetime import date

from django.contrib.auth import views as auth_views
from django.urls import path, register_converter

from .forms import LoginForm
from .views import alarms as alarm_views
from .views import auth as auth_views_local
from .views import board_settings as board_settings_views
from .views import calendar as calendar_views
from .views import collect as collect_views
from .views.common import HIGH, LOW
from .views import feedback as feedback_views
from .views import help as help_views
from .views import leave as leave_views
from .views import manage as manage_views
from .views import roster as roster_views


class IsoDateConverter:
    regex = r"\d{4}-\d{2}-\d{2}"

    def to_python(self, value):
        d = date.fromisoformat(value)
        if not LOW <= d <= HIGH:  # 범위 밖(예: 9999-12-31)은 날짜 계산이 넘쳐 500 이 났다 → 404
            raise ValueError(value)
        return d

    def to_url(self, value):
        return value.isoformat()


register_converter(IsoDateConverter, "isodate")

urlpatterns = [
    path("login/", auth_views.LoginView.as_view(template_name="duty/login.html", authentication_form=LoginForm), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("password/", auth_views_local.PasswordChange.as_view(), name="password_change"),
    path("password/forgot/", auth_views_local.forgot, name="password_forgot"),
    path("", roster_views.roster, name="roster"),
    path("day/<isodate:d>/", roster_views.day, name="day"),
    path("cell/<isodate:d>/<str:cell>/", roster_views.cell, name="cell"),
    path("memo/<str:scope>/<isodate:d>/", roster_views.memo, name="memo"),
    path("me/", roster_views.me, name="me"),
    path("me/export.xlsx", roster_views.me_export, name="me_export"),
    path("export.xlsx", roster_views.roster_export, name="roster_export"),
    path("leave/", leave_views.index, name="leave"),
    path("leave/<int:pk>/delete/", leave_views.delete, name="leave_delete"),
    path("prefs/", roster_views.roster_prefs, name="roster_prefs"),
    path("collect/", collect_views.index, name="collect_index"),
    path("collect/<int:pid>/<str:code>/", collect_views.table, name="collect_table"),
    path("collect/<int:pid>/<str:code>/upload/", collect_views.upload, name="collect_upload"),
    path("collect/<int:pid>/<str:code>/export.csv", collect_views.export, name="collect_export"),
    path("periods/", manage_views.period_list, name="periods"),
    path("periods/<int:pid>/", manage_views.period_detail, name="period_detail"),
    path("periods/<int:pid>/action/<str:action>/", manage_views.period_action, name="period_action"),
    path("periods/<int:pid>/delete/", manage_views.period_delete, name="period_delete"),
    path("periods/<int:pid>/move/", manage_views.period_move, name="period_move"),
    path("periods/<int:pid>/publish/", manage_views.period_publish, name="period_publish"),
    path("stats/", manage_views.stats_view, name="stats"),
    path("changes/", manage_views.change_log, name="changes"),
    path("settings/", board_settings_views.index, name="board_settings"),
    path("feedback/", feedback_views.index, name="feedback"),
    path("alarms/", alarm_views.index, name="alarms"),
    path("alarms/telegram/unlink/", alarm_views.telegram_unlink, name="alarm_telegram_unlink"),
    path("alarms/telegram/link/", alarm_views.telegram_link, name="alarm_telegram_link"),
    path("alarms/telegram/link/check/", alarm_views.telegram_link_check, name="alarm_telegram_check"),
    path("alarms/changes/", alarm_views.notify_changes, name="alarm_notify_changes"),
    path("alarms/rules/new/", alarm_views.rule_new, name="alarm_rule_new"),
    path("alarms/rules/<int:pk>/", alarm_views.rule_edit, name="alarm_rule_edit"),
    path("alarms/rules/<int:pk>/delete/", alarm_views.rule_delete, name="alarm_rule_delete"),
    path("alarms/rules/<int:pk>/toggle/", alarm_views.rule_toggle, name="alarm_rule_toggle"),
    path("alarms/push/subscribe/", alarm_views.push_subscribe, name="alarm_push_subscribe"),
    path("alarms/push/unsubscribe/", alarm_views.push_unsubscribe, name="alarm_push_unsubscribe"),
    path("alarms/push/<int:pk>/delete/", alarm_views.push_delete, name="alarm_push_delete"),
    path("alarms/push/delete-all/", alarm_views.push_delete_all, name="alarm_push_delete_all"),
    path("alarms/push/test/", alarm_views.push_test, name="alarm_push_test"),
    path("help/", help_views.index, name="help"),
    path("help/video/<str:name>.mp4", help_views.video, name="help_video"),
    path("help/dismiss/", help_views.dismiss, name="help_dismiss"),
    path("help/install/", help_views.install, name="help_install"),
    path("help/push/", alarm_views.help_push, name="help_push"),
    path("sw.js", alarm_views.sw_js, name="sw_js"),
    path("manifest.webmanifest", alarm_views.manifest, name="manifest"),
    path("help/telegram/", alarm_views.help_telegram, name="help_telegram"),
    path("alarms/calendar/issue/", alarm_views.calendar_issue, name="alarm_calendar_issue"),
    path("alarms/calendar/shifts/", alarm_views.calendar_shifts, name="alarm_calendar_shifts"),
    path("alarms/calendar/revoke/", alarm_views.calendar_revoke, name="alarm_calendar_revoke"),
    path("help/calendar/", alarm_views.help_calendar, name="help_calendar"),
    path("calendar/<str:token>.ics", calendar_views.feed, name="calendar_feed"),
]
