# Trimmed from noctalia-dev/umbriel main (aaed902ba391), MIT: only project(), dependency(), find_program(), subdir() and if/endif.
umbrielfx_egl_dep = dependency('egl')
umbrielfx_gbm_dep = dependency('gbm')
umbrielfx_glesv2_dep = dependency('glesv2')
if umbrielfx_eglext_version < 20210604
endif
if lcms2_dep.found()
else
endif
if cc.has_argument('-fmacro-prefix-map=/prefix/to/hide=')
else
endif
if tracy_dep.found()
endif
umbrielfx_shader_embed = find_program(
umbrielfx_dep = declare_dependency(
if build_tests
  if cc.get_define('WLR_HAS_GLES2_RENDERER', prefix: '#include <wlr/config.h>', dependencies: wlroots_dep) == '1'
  endif
    find_program('tests/abi_compare.sh', native: true),
endif
