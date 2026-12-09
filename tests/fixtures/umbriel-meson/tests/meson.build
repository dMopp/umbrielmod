# Trimmed from noctalia-dev/umbriel main (aaed902ba391), MIT: only project(), dependency(), find_program(), subdir() and if/endif.
if native_drm_policy_supported
endif
if wlr_has_drm_backend
endif
  find_program('validate_config.sh'),
  dependencies: [wayland_client_dep, libdrm_dep, dependency('gbm')],
  dependencies: [xcb_dep, dependency('xcb-xtest')],
  dependencies: [dependency('libei-1.0', version: '>=1.3')],
  dependencies: [xcb_dep, dependency('xcb-xfixes')],
  dependencies: [wayland_client_dep, libdrm_dep, dependency('gbm')],
  dependencies: [wayland_client_dep, dependency('libei-1.0', version: '>=1.3')],
