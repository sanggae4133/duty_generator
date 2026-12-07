import time

from django.contrib import messages
from django.contrib.auth import authenticate
from django.contrib.auth import views as auth_views
from django.contrib.auth.forms import PasswordChangeForm
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.utils import timezone

from ..errors import DutyError
from ..services import accounts, password_reset

MIN_SECONDS = 2  # 인증번호 받기 응답의 최소 시간: 텔레그램을 실제로 불렀는지 시간으로 드러나지 않게


class DifferentPasswordForm(PasswordChangeForm):
    def __init__(self, user, *args, request=None, **kwargs):
        self.request = request
        super().__init__(user, *args, **kwargs)

    def clean_old_password(self):
        """authenticate 로 확인해 로그인과 같이 실패를 세고 잠근다(axes). 그냥 check_password 면 잠금 없이 맞춰 볼 수 있다."""
        old = self.cleaned_data["old_password"]
        if authenticate(self.request, username=self.user.get_username(), password=old) is None:
            raise ValidationError(self.error_messages["password_incorrect"], code="password_incorrect")
        return old

    def clean(self):
        data = super().clean()
        if data.get("new_password1") and data.get("new_password1") == data.get("old_password"):
            raise ValidationError("지금 비밀번호와 다른 비밀번호를 입력하세요.")
        return data


class PasswordChange(auth_views.PasswordChangeView):
    form_class = DifferentPasswordForm
    template_name = "duty/password_change.html"
    success_url = "/"

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "request": self.request}

    def form_valid(self, form):
        response = super().form_valid(form)
        accounts.password_changed(self.request.user)
        messages.success(self.request, "비밀번호를 바꿨습니다.")
        return response


def forgot(request):
    """비밀번호 찾기(로그인 불필요): 아이디 → 텔레그램 인증번호 → 새 비밀번호. 계정·연결 여부는 드러내지 않는다."""
    ctx = {"available": password_reset.available(), "step": "ask"}
    if request.method != "POST" or not ctx["available"]:
        return render(request, "duty/password_forgot.html", ctx)
    username = request.POST.get("username", "").strip()[:150]
    ctx.update(step="code", username=username)
    if request.POST.get("step") == "send":
        started = time.monotonic()
        password_reset.request_code_later(username, timezone.now())  # 발송은 따로: 응답 시간이 늘 같다
        time.sleep(max(0.0, MIN_SECONDS - (time.monotonic() - started)))
        ctx["sent"] = True
        return render(request, "duty/password_forgot.html", ctx)
    try:
        password_reset.reset_password(username, request.POST.get("code", ""), request.POST.get("new_password1", ""),
                                      request.POST.get("new_password2", ""), timezone.now())
    except DutyError as e:
        ctx["errors"] = [str(e)]
    except ValidationError as e:
        ctx["errors"] = e.messages
    else:
        messages.success(request, "비밀번호를 바꿨습니다. 새 비밀번호로 로그인하세요.")
        return redirect("login")
    return render(request, "duty/password_forgot.html", ctx, status=400)
