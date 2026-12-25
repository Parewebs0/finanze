// Node-API side of Panel.swift. Its binary interface does not change between
// Electron versions, so the module needs no rebuild when Electron is updated.
#include <node_api.h>
#include <stdlib.h>
#include <string.h>

extern bool panel_create(void (*callback)(const char *));
extern bool panel_update(const char *json, int theme);
extern void panel_show(double x, double y, double width, double height);
extern void panel_hide(void);
extern bool panel_visible(void);

static napi_threadsafe_function on_action;

static void deliver(napi_env env, napi_value callback, void *context, void *data) {
  char *action = data;
  if (env != NULL && callback != NULL) {
    napi_value undefined, argument;
    napi_get_undefined(env, &undefined);
    napi_create_string_utf8(env, action, NAPI_AUTO_LENGTH, &argument);
    napi_call_function(env, undefined, callback, 1, &argument, NULL);
  }
  free(action);
}

static void send_action(const char *action) {
  char *copy = strdup(action);
  if (on_action == NULL ||
      napi_call_threadsafe_function(on_action, copy, napi_tsfn_nonblocking) != napi_ok) {
    free(copy);
  }
}

static napi_value boolean(napi_env env, bool value) {
  napi_value result;
  napi_get_boolean(env, value, &result);
  return result;
}

// create(onAction: (action: string) => void): boolean
static napi_value create(napi_env env, napi_callback_info info) {
  size_t argc = 1;
  napi_value argv[1], name;
  napi_get_cb_info(env, info, &argc, argv, NULL, NULL);
  if (argc < 1 || on_action != NULL) return boolean(env, on_action != NULL);

  napi_create_string_utf8(env, "finanze.panel", NAPI_AUTO_LENGTH, &name);
  if (napi_create_threadsafe_function(env, argv[0], NULL, name, 0, 1, NULL, NULL, NULL,
                                      deliver, &on_action) != napi_ok) {
    on_action = NULL;
    return boolean(env, false);
  }
  // It must not keep the application open
  napi_unref_threadsafe_function(env, on_action);
  return boolean(env, panel_create(send_action));
}

// update(json: string, theme: number): boolean
static napi_value update(napi_env env, napi_callback_info info) {
  size_t argc = 2, length = 0;
  napi_value argv[2];
  int32_t theme = -1;
  napi_get_cb_info(env, info, &argc, argv, NULL, NULL);
  if (argc < 2 ||
      napi_get_value_string_utf8(env, argv[0], NULL, 0, &length) != napi_ok) {
    return boolean(env, false);
  }
  char *json = malloc(length + 1);
  if (json == NULL) return boolean(env, false);
  napi_get_value_string_utf8(env, argv[0], json, length + 1, &length);
  napi_get_value_int32(env, argv[1], &theme);
  bool updated = panel_update(json, theme);
  free(json);
  return boolean(env, updated);
}

// show(x: number, y: number, width: number, height: number): void
static napi_value show(napi_env env, napi_callback_info info) {
  size_t argc = 4;
  napi_value argv[4];
  double area[4] = {0};
  napi_get_cb_info(env, info, &argc, argv, NULL, NULL);
  for (size_t i = 0; i < argc && i < 4; i++) {
    napi_get_value_double(env, argv[i], &area[i]);
  }
  panel_show(area[0], area[1], area[2], area[3]);
  return NULL;
}

static napi_value hide(napi_env env, napi_callback_info info) {
  panel_hide();
  return NULL;
}

static napi_value visible(napi_env env, napi_callback_info info) {
  return boolean(env, panel_visible());
}

NAPI_MODULE_INIT() {
  const struct {
    const char *name;
    napi_callback call;
  } methods[] = {{"create", create}, {"update", update}, {"show", show},
                 {"hide", hide},     {"visible", visible}};
  for (size_t i = 0; i < sizeof(methods) / sizeof(methods[0]); i++) {
    napi_value function;
    napi_create_function(env, methods[i].name, NAPI_AUTO_LENGTH, methods[i].call, NULL,
                         &function);
    napi_set_named_property(env, exports, methods[i].name, function);
  }
  return exports;
}
