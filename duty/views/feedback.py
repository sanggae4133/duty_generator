from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.utils import timezone

from ..errors import DutyError
from ..models import Feedback
from ..services import feedback


@login_required
def index(request):
    page = feedback.clean_page(request.GET.get("from"))
    kind, text = Feedback.Kind.BUG, ""
    if request.method == "POST":
        kind, text, page = request.POST.get("kind", ""), request.POST.get("text", ""), request.POST.get("page", "")
        try:
            feedback.submit(request.user, kind, text, page, timezone.now())
        except DutyError as e:
            messages.error(request, str(e))
            page = feedback.clean_page(page)
        else:
            messages.success(request, "보냈습니다. 관리자가 확인합니다.")
            return redirect("feedback")
    mine = Feedback.objects.filter(created_by=request.user)
    recent = list(mine.exclude(status=Feedback.Status.NEW).order_by("-created_at", "-pk")[:20])
    rows = sorted(list(mine.filter(status=Feedback.Status.NEW)) + recent, key=lambda f: (f.created_at, f.pk), reverse=True)
    for f in rows:
        f.link = feedback.issue_link(f)
    return render(request, "duty/feedback.html", {"rows": rows, "kind": kind, "text": text, "page": page})
