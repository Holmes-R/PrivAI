from django.urls import path
from . import views

urlpatterns = [
    path("questions/<int:pk>/report/", views.report_answer, {"global_question": True}, name="report-global"),
    path("chat/<int:pk>/report/", views.report_answer, name="report-answer"),
    path("reports/<int:pk>/resolve/", views.resolve_report, name="resolve-report"),
    path("chat/", views.ChatHistoryListView.as_view(), name="chat-history"),
]
