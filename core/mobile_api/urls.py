from django.urls import path
from . import views

urlpatterns = [
    path('session/', views.session, name='hope_mobile_session'),
    path('login/', views.sign_in, name='hope_mobile_login'),
    path('logout/', views.sign_out, name='hope_mobile_logout'),
    path('agenda/', views.agenda, name='hope_mobile_agenda'),
    path('appointments/<int:appointment_id>/gemini-authorization/', views.authorize_clinical_gemini, name='hope_mobile_gemini_authorization'),
    path('appointments/<int:appointment_id>/transcript/', views.transcript, name='hope_mobile_transcript'),
]
