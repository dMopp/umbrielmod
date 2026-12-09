# Trimmed from noctalia-dev/umbriel main (aaed902ba391), MIT: only project(), dependency(), find_program(), subdir() and if/endif.
project(
  'umbriel',
  ['c', 'cpp'],
  version: files('VERSION'),
  meson_version: '>=1.3',
  default_options: [
    'cpp_std=c++23',
    'warning_level=2',
    'werror=false',
    'b_ndebug=if-release',
  ],
)
git_program = find_program('git', required: false)
if git_program.found()
else
endif
wayland_server_dep = dependency('wayland-server', version: '>=1.24')
wayland_client_dep = dependency('wayland-client')
wayland_protocols_dep = dependency('wayland-protocols', version: '>=1.47')
wlroots_dep = dependency('wlroots-0.20', version: ['>=0.20.1', '<0.21.0'])
if harness_opt.enabled() or (harness_opt.auto() and get_option('buildtype') == 'debug')
endif
if cpp.get_define('WLR_HAS_SESSION', prefix: '#include <wlr/config.h>', dependencies: wlroots_dep) != '1'
endif
if cpp.get_define('WLR_HAS_LIBINPUT_BACKEND', prefix: '#include <wlr/config.h>', dependencies: wlroots_dep) != '1'
endif
if cpp.get_define('WLR_HAS_XWAYLAND', prefix: '#include <wlr/config.h>', dependencies: wlroots_dep) != '1'
endif
if jemalloc_option.enabled() and not is_glibc
endif
if is_glibc
  jemalloc_dep = dependency('jemalloc', required: jemalloc_option)
  if jemalloc_dep.found()
  endif
endif
xkbcommon_dep = dependency('xkbcommon', version: '>=1.10.0')
libinput_dep = dependency('libinput', version: '>=1.29')
libeis_dep = dependency('libeis-1.0', version: '>=1.3')
pixman_dep = dependency('pixman-1', version: '>=0.43.0')
tomlplusplus_dep = dependency('tomlplusplus')
nlohmann_json_dep = dependency('nlohmann_json')
cairo_dep = dependency('cairo')
pangocairo_dep = dependency('pangocairo')
libdrm_dep = dependency('libdrm', version: '>=2.4.129')
libdisplay_info_dep = dependency('libdisplay-info', version: '>=0.3.0')
libudev_dep = dependency('libudev', required: false)
lcms2_dep = dependency('lcms2', required: get_option('lcms2'))
libsystemd_dep = dependency('libsystemd', version: '>=243', required: get_option('localed'))
xcb_dep = dependency('xcb')
xcb_icccm_dep = dependency('xcb-icccm')
xcb_ewmh_dep = dependency('xcb-ewmh')
xcb_shape_dep = dependency('xcb-shape')
xcb_randr_dep = dependency('xcb-randr')
if native_drm_policy_supported
endif
wayland_scanner = find_program('wayland-scanner')
layer_shell_protocol_dep = declare_dependency(
tracy_dep = dependency('tracy', required: get_option('tracy'))
if tracy_dep.found()
  if not cpp.has_function(
  endif
endif
subdir('umbrielfx')
wayland_protocols_enums = declare_dependency(
umbriel_pure_dep = declare_dependency(
if lcms2_dep.found()
else
endif
if lcms2_dep.found()
endif
umbriel_core_dep = declare_dependency(
if build_tests
  xcb_render_dep = dependency('xcb-render')
  subdir('tests')
endif
if build_tests
    find_program('bash'),
endif
