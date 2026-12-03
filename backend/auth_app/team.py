from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from .models import Membership, Workspace
from .serializer import (
    InvitationCreateSerializer,
    MemberRoleSerializer,
    WorkspaceSerializer,
)
from .workspaces import (
    accept_invitation,
    can_manage,
    invite_member,
    personal_workspace,
    remove_member,
    set_member_role,
)


@login_required(login_url="/login/")
@require_http_methods(["GET", "POST"])
@transaction.atomic
def teams(request):
    personal_workspace(request.user)
    params = request.POST
    token = None
    if request.method == "POST":
        action = params.get("action")
        try:
            if action == "create":
                form = WorkspaceSerializer(data={"name": params.get("name")})
                if not form.is_valid():
                    raise ValueError("Enter a workspace name up to 120 characters.")
                team = form.save(owner=request.user, cloud_generation_allowed=False)
                Membership.objects.create(
                    workspace=team, user=request.user, role="owner"
                )
            elif action == "accept":
                accept_invitation(request.user, params.get("token", ""))
            else:
                team = get_object_or_404(
                    Workspace.objects.select_for_update(), pk=params.get("workspace")
                )
                if (team.is_personal and action != "policy") or not can_manage(
                    request.user, team
                ):
                    raise PermissionDenied
                if action in ("sharepoint-connect", "sharepoint-retry"):
                    if not request.user.is_staff:
                        raise PermissionDenied
                    from document_app.sharepoint import configure_library
                    configure_library(team, request.user, retry=action == "sharepoint-retry")
                elif action == "invite":
                    form = InvitationCreateSerializer(data=params)
                    if not form.is_valid():
                        raise ValueError("Choose a valid email and role.")
                    token = invite_member(
                        team, invited_by=request.user, **form.validated_data
                    )
                elif action == "policy":
                    team.cloud_generation_allowed = params.get("cloud") == "on"
                    team.save(update_fields=["cloud_generation_allowed"])
                elif action in ("role", "remove"):
                    member = get_object_or_404(
                        team.memberships, pk=params.get("member")
                    )
                    if action == "remove":
                        remove_member(team, member)
                    else:
                        form = MemberRoleSerializer(data=params)
                        if not form.is_valid():
                            raise ValueError("Choose a valid role.")
                        set_member_role(team, member, form.validated_data["role"])
                else:
                    raise ValueError("Unknown operation.")
        except ValueError as exc:
            return HttpResponseBadRequest(str(exc), content_type="text/plain")
        if not token:
            return redirect("workspaces")
    from feedback_app.models import QualityReport

    return render(
        request,
        "workspaces.html",
        {
            "memberships": request.user.memberships.select_related(
                "workspace"
            ).prefetch_related("workspace__memberships__user"),
            "invitation": token,
            "reports": QualityReport.reviewable(request.user).select_related(
                "history", "document", "global_question"
            ),
            "oidc": settings.OIDC_ISSUER,
            "sharepoint_drive": settings.SHAREPOINT_DRIVE_ID if request.user.is_staff else "",
        },
    )
