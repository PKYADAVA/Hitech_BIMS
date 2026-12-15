from django.urls import path

from . import views

urlpatterns = [
    path("security/devices/", views.signed_in_devices, name="signed_in_devices"),
    path("security/sign-in-rules/", views.sign_in_rules, name="sign_in_rules"),
    path("security/device-policy/", views.device_policy, name="device_policy"),
    path("security/my-devices/", views.my_devices, name="my_devices"),
]
