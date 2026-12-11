/* Independent C Limited API reference for the Rust recognition protocol.
 * Only exact immutable argv strings, a local option map, and Python-owned
 * output objects. No custom Python conversions or configuration mutation.
 * Use Stable ABI refcount functions throughout so ownership operations follow
 * the running interpreter even when built with newer headers. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <string.h>

#define MISS 1
#define ERROR -1

static int text(PyObject *obj, const char **p, Py_ssize_t *n) {
    if (!PyUnicode_CheckExact(obj)) return MISS;
    *p = PyUnicode_AsUTF8AndSize(obj, n);
    if (*p) return 0;
    if (PyErr_ExceptionMatches(PyExc_UnicodeEncodeError)) {
        PyErr_Clear();
        return MISS;
    }
    return ERROR;
}

static int lookup(PyObject *options, PyObject *name, PyObject **desc) {
    *desc = PyDict_GetItemWithError(options, name);
    if (!*desc) return PyErr_Occurred() ? ERROR : MISS;
    Py_IncRef(*desc);
    return 0;
}

static int opcode(PyObject *desc, long long *op) {
    if (!PyTuple_CheckExact(desc) || PyTuple_Size(desc) != 2) return MISS;
    PyObject *key = PyTuple_GetItem(desc, 0), *kind = PyTuple_GetItem(desc, 1);
    if (!PyUnicode_CheckExact(key) || !PyLong_CheckExact(kind)) return MISS;
    int overflow = 0;
    *op = PyLong_AsLongLongAndOverflow(kind, &overflow);
    if (PyErr_Occurred()) return ERROR;
    return overflow || *op < 0 || *op > 4 ? MISS : 0;
}

static int emit(PyObject *plan, PyObject *desc, PyObject *value) {
    PyObject *row = PyTuple_Pack(2, desc, value);
    if (!row) return ERROR;
    int rc = PyList_Append(plan, row);
    Py_DecRef(row);
    return rc;
}

static int next_option(PyObject *argv, Py_ssize_t i, Py_ssize_t count) {
    if (i >= count) return 0;
    const char *p; Py_ssize_t n;
    int rc = text(PyTuple_GetItem(argv, i), &p, &n);
    if (rc) return rc;
    return n && p[0] == '-' ? 0 : MISS;
}

static int alpha_ascii(unsigned char c) {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z');
}

static int recognize(PyObject *options, PyObject *argv, int clusters, PyObject *plan) {
    Py_ssize_t count = PyTuple_Size(argv);
    for (Py_ssize_t i = 0; i < count; ++i) {
        PyObject *token = PyTuple_GetItem(argv, i);
        const char *p; Py_ssize_t n;
        int rc = text(token, &p, &n);
        if (rc) return rc;
        if (n < 2 || p[0] != '-' || (n == 2 && p[1] == '-')) return MISS;
        const char *eq = memchr(p, '=', (size_t)n);
        Py_ssize_t name_len = eq ? eq - p : n;
        PyObject *name = eq ? PyUnicode_FromStringAndSize(p, name_len) : token;
        if (!name) return ERROR;
        if (!eq) Py_IncRef(name);
        PyObject *desc = NULL;
        rc = lookup(options, name, &desc);
        Py_DecRef(name);
        if (rc == ERROR) return rc;
        if (rc == 0) {
            long long op;
            rc = opcode(desc, &op);
            if (!rc && op == 0) {
                PyObject *raw = NULL;
                if (eq) {
                    raw = PyUnicode_FromStringAndSize(eq + 1, n - name_len - 1);
                    if (!raw) rc = ERROR;
                } else {
                    ++i;
                    if (i >= count) rc = MISS;
                    else {
                        raw = PyTuple_GetItem(argv, i);
                        Py_IncRef(raw);
                        const char *v; Py_ssize_t size;
                        rc = text(raw, &v, &size);
                        if (!rc && size && v[0] == '-') rc = MISS;
                    }
                }
                if (!rc) rc = emit(plan, desc, raw);
                Py_DecRef(raw);  /* Accepts NULL on an allocation failure or miss. */
            } else if (!rc) {
                rc = eq ? MISS : next_option(argv, i+1, count);
                if (!rc) rc = emit(plan, desc, Py_None);
            }
            Py_DecRef(desc);
            if (rc) return rc;
        } else {
            if (!clusters || eq || name_len <= 2 || p[1] == '-') return MISS;
            rc = next_option(argv, i+1, count);
            if (rc) return rc;
            for (Py_ssize_t j = 1; j < name_len; ++j) {
                if (!alpha_ascii((unsigned char)p[j])) return MISS;
                char short_name[2] = {'-', p[j]};
                name = PyUnicode_FromStringAndSize(short_name, 2);
                if (!name) return ERROR;
                rc = lookup(options, name, &desc);
                Py_DecRef(name);
                if (rc) return rc;
                long long op;
                rc = opcode(desc, &op);
                if (!rc) rc = op == 0 ? MISS : emit(plan, desc, Py_None);
                Py_DecRef(desc);
                if (rc) return rc;
            }
        }
    }
    return 0;
}

static PyObject *scan(PyObject *self, PyObject *args) {
    (void)self;
    PyObject *options, *argv, *flag;
    if (!PyArg_UnpackTuple(args, "scan", 3, 3, &options, &argv, &flag)) return NULL;
    if (!PyDict_CheckExact(options) || !PyTuple_CheckExact(argv) ||
        (flag != Py_True && flag != Py_False)) {
        PyErr_SetString(PyExc_TypeError, "scan requires dict, tuple, bool");
        return NULL;
    }
    PyObject *plan = PyList_New(0);
    if (!plan) return NULL;
    int rc = recognize(options, argv, flag == Py_True, plan);
    if (!rc) return plan;
    Py_DecRef(plan);
    if (rc == MISS) {
        /* Use the running interpreter's refcount functions. Recent headers'
         * macros can treat None as immortal even on older ABI3 runtimes. */
        Py_IncRef(Py_None);
        return Py_None;
    }
    return NULL;
}

static int module_exec(PyObject *m) {
    if (PyModule_AddIntConstant(m, "PROTOCOL", 1) < 0 ||
        PyModule_AddStringConstant(m, "IMPLEMENTATION", "c") < 0 ||
        PyModule_AddStringConstant(m, "PYTHON_ABI", "cp310-abi3") < 0) return -1;
    return 0;
}
static PyMethodDef methods[] = {{"scan", scan, METH_VARARGS, NULL}, {NULL, NULL, 0, NULL}};
static PyModuleDef_Slot slots[] = {{Py_mod_exec, module_exec}, {0, NULL}};
static struct PyModuleDef module = {
    PyModuleDef_HEAD_INIT, "_kwconf_flat", "Experimental KWConf flat scanner", 0,
    methods, slots, NULL, NULL, NULL
};
PyMODINIT_FUNC PyInit__kwconf_flat(void) { return PyModuleDef_Init(&module); }
