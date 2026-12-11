//! KWConf flat recognition experiment. Python owns all object allocation,
//! token lifetimes, coercion, validation and user-facing diagnostics.
#![cfg_attr(not(feature = "std-runtime"), no_std)]

#[cfg(not(panic = "abort"))]
compile_error!("the probe requires panic=abort");
#[cfg(any(not(Py_LIMITED_API), Py_3_11, Py_GIL_DISABLED, PyPy, GraalPy, RustPython))]
compile_error!("the probe requires conventional CPython cp310-abi3");

use core::ffi::{c_int, c_void};
use core::ptr::{addr_of_mut, null, null_mut};
use pyo3_ffi as f;

type Obj = *mut f::PyObject;
const VALUE: i64 = 0;
#[cfg(feature = "std-runtime")]
const IMPLEMENTATION: &core::ffi::CStr = c"rust-std";
#[cfg(not(feature = "std-runtime"))]
const IMPLEMENTATION: &core::ffi::CStr = c"rust-nostd";

#[cfg(not(feature = "std-runtime"))]
#[panic_handler]
fn panic(_: &core::panic::PanicInfo<'_>) -> ! {
    unsafe { f::Py_FatalError(c"KWConf flat scanner internal panic".as_ptr()) }
}

// The narrowed bindings declare alloc, but the scanner must never use it.
#[cfg(not(feature = "std-runtime"))]
struct NoRustHeap;
#[cfg(not(feature = "std-runtime"))]
unsafe impl core::alloc::GlobalAlloc for NoRustHeap {
    unsafe fn alloc(&self, _: core::alloc::Layout) -> *mut u8 {
        f::Py_FatalError(c"KWConf flat scanner requested Rust allocation".as_ptr())
    }
    unsafe fn dealloc(&self, _: *mut u8, _: core::alloc::Layout) {
        f::Py_FatalError(c"KWConf flat scanner requested Rust deallocation".as_ptr())
    }
}
#[cfg(not(feature = "std-runtime"))]
#[global_allocator]
static RUST_HEAP: NoRustHeap = NoRustHeap;

#[derive(Clone, Copy)]
enum Failure { Miss, Python }
type Result<T> = core::result::Result<T, Failure>;

// Own every new reference and every dictionary lookup result across a call
// that can allocate or reenter Python. Never retain a raw pointer to mutable
// container storage. All calls are made under the conventional CPython GIL.
struct Owned(Obj);
impl Owned {
    unsafe fn new(p: Obj) -> Result<Self> {
        if p.is_null() { Err(Failure::Python) } else { Ok(Self(p)) }
    }
    unsafe fn retain(p: Obj) -> Self {
        f::Py_IncRef(p);
        Self(p)
    }
    fn into_ptr(mut self) -> Obj {
        core::mem::replace(&mut self.0, null_mut())
    }
    // UTF8 storage belongs to an exact immutable Unicode object retained by
    // self; the returned slice cannot outlive this strong reference.
    fn bytes(&self) -> Result<&[u8]> {
        unsafe {
            if f::PyUnicode_CheckExact(self.0) == 0 { return Err(Failure::Miss); }
            let mut n = 0;
            let ptr = f::PyUnicode_AsUTF8AndSize(self.0, &mut n);
            if ptr.is_null() {
                if f::PyErr_ExceptionMatches(f::PyExc_UnicodeEncodeError) != 0 {
                    f::PyErr_Clear();
                    return Err(Failure::Miss);
                }
                return Err(Failure::Python);
            }
            Ok(core::slice::from_raw_parts(ptr.cast(), n as usize))
        }
    }
}
impl Drop for Owned {
    fn drop(&mut self) {
        if !self.0.is_null() { unsafe { f::Py_DecRef(self.0) } }
    }
}
unsafe fn item(tuple: Obj, i: isize) -> Result<Owned> {
    let p = f::PyTuple_GetItem(tuple, i);
    if p.is_null() { Err(Failure::Python) } else { Ok(Owned::retain(p)) }
}
unsafe fn unicode(bytes: &[u8]) -> Result<Owned> {
    Owned::new(f::PyUnicode_FromStringAndSize(bytes.as_ptr().cast(), bytes.len() as _))
}
unsafe fn lookup(options: Obj, spelling: Obj) -> Result<Option<Owned>> {
    let p = f::PyDict_GetItemWithError(options, spelling);
    if p.is_null() {
        if f::PyErr_Occurred().is_null() { Ok(None) } else { Err(Failure::Python) }
    } else {
        // Retain immediately; a later allocation could run finalizers.
        Ok(Some(Owned::retain(p)))
    }
}
unsafe fn opcode(desc: &Owned) -> Result<i64> {
    if f::PyTuple_CheckExact(desc.0) == 0 || f::PyTuple_Size(desc.0) != 2 {
        return Err(Failure::Miss);
    }
    let key = item(desc.0, 0)?;
    let op = item(desc.0, 1)?;
    if f::PyUnicode_CheckExact(key.0) == 0 || f::PyLong_CheckExact(op.0) == 0 {
        return Err(Failure::Miss);
    }
    let mut overflow = 0;
    let n = f::PyLong_AsLongLongAndOverflow(op.0, &mut overflow);
    if !f::PyErr_Occurred().is_null() { return Err(Failure::Python); }
    if overflow != 0 || !(0..=4).contains(&n) { return Err(Failure::Miss); }
    Ok(n)
}
unsafe fn emit(plan: &Owned, desc: &Owned, value: Obj) -> Result<()> {
    let row = Owned::new(f::PyTuple_Pack(2, desc.0, value))?;
    if f::PyList_Append(plan.0, row.0) < 0 { Err(Failure::Python) } else { Ok(()) }
}
unsafe fn next_is_option(argv: Obj, i: isize, count: isize) -> Result<bool> {
    if i >= count { return Ok(true); }
    let token = item(argv, i)?;
    Ok(token.bytes()?.starts_with(b"-"))
}
unsafe fn recognize(options: Obj, argv: Obj, clusters: bool) -> Result<Owned> {
    let plan = Owned::new(f::PyList_New(0))?;
    let count = f::PyTuple_Size(argv);
    let mut i = 0;
    while i < count {
        let token = item(argv, i)?;
        let bytes = token.bytes()?;
        if !bytes.starts_with(b"-") || bytes == b"-" || bytes == b"--" {
            return Err(Failure::Miss);
        }
        // All split positions are ASCII '=' boundaries in valid UTF8.
        let (name, inline) = match bytes.iter().position(|&b| b == b'=') {
            Some(eq) => (&bytes[..eq], Some(&bytes[eq+1..])),
            None => (bytes, None),
        };
        let spelling = if inline.is_some() { unicode(name)? } else { Owned::retain(token.0) };
        if let Some(desc) = lookup(options, spelling.0)? {
            let op = opcode(&desc)?;
            if op == VALUE {
                let raw = match inline {
                    Some(value) => unicode(value)?,
                    None => {
                        i += 1;
                        if i >= count { return Err(Failure::Miss); }
                        let value = item(argv, i)?;
                        if value.bytes()?.starts_with(b"-") { return Err(Failure::Miss); }
                        value
                    }
                };
                emit(&plan, &desc, raw.0)?;
            } else {
                if inline.is_some() || !next_is_option(argv, i+1, count)? {
                    return Err(Failure::Miss);
                }
                emit(&plan, &desc, f::Py_None())?;
            }
        } else {
            // Exact short aliases take priority. Only all-bare ASCII clusters
            // are claimed; attached values and invalid clusters delegate.
            if !clusters || inline.is_some() || name.starts_with(b"--") || name.len() <= 2
                || !name[1..].iter().all(u8::is_ascii_alphabetic)
                || !next_is_option(argv, i+1, count)? {
                return Err(Failure::Miss);
            }
            for &ch in &name[1..] {
                let short = unicode(&[b'-', ch])?;
                let desc = lookup(options, short.0)?.ok_or(Failure::Miss)?;
                if opcode(&desc)? == VALUE { return Err(Failure::Miss); }
                emit(&plan, &desc, f::Py_None())?;
            }
        }
        i += 1;
    }
    Ok(plan)
}
unsafe extern "C" fn scan(_: Obj, args: Obj) -> Obj {
    // METH_VARARGS supplies an exact tuple. Caller passes an ordinary local
    // option map, an immutable argv tuple and an exact boolean. Defensive
    // type checks also make malformed private API calls non-crashing.
    if f::PyTuple_Size(args) != 3 {
        f::PyErr_SetString(f::PyExc_TypeError, c"scan requires dict, tuple, bool".as_ptr());
        return null_mut();
    }
    let options = f::PyTuple_GetItem(args, 0);
    let argv = f::PyTuple_GetItem(args, 1);
    let flag = f::PyTuple_GetItem(args, 2);
    if f::PyDict_CheckExact(options) == 0 || f::PyTuple_CheckExact(argv) == 0
        || (flag != f::Py_True() && flag != f::Py_False()) {
        f::PyErr_SetString(f::PyExc_TypeError, c"scan requires dict, tuple, bool".as_ptr());
        return null_mut();
    }
    match recognize(options, argv, flag == f::Py_True()) {
        Ok(plan) => plan.into_ptr(),
        Err(Failure::Miss) => Owned::retain(f::Py_None()).into_ptr(),
        Err(Failure::Python) => null_mut(),
    }
}
unsafe extern "C" fn module_exec(module: Obj) -> c_int {
    if f::PyModule_AddIntConstant(module, c"PROTOCOL".as_ptr(), 1) < 0
        || f::PyModule_AddStringConstant(module, c"IMPLEMENTATION".as_ptr(), IMPLEMENTATION.as_ptr()) < 0
        || f::PyModule_AddStringConstant(module, c"PYTHON_ABI".as_ptr(), c"cp310-abi3".as_ptr()) < 0 { -1 } else { 0 }
}
static mut METHODS: [f::PyMethodDef; 2] = [
    f::PyMethodDef { ml_name: c"scan".as_ptr(), ml_meth: f::PyMethodDefPointer { PyCFunction: scan }, ml_flags: f::METH_VARARGS, ml_doc: null() },
    f::PyMethodDef::zeroed(),
];
static mut SLOTS: [f::PyModuleDef_Slot; 2] = [
    f::PyModuleDef_Slot { slot: f::Py_mod_exec, value: module_exec as *mut c_void },
    f::PyModuleDef_Slot { slot: 0, value: null_mut() },
];
static mut MODULE: f::PyModuleDef = f::PyModuleDef {
    m_base: f::PyModuleDef_HEAD_INIT,
    m_name: c"_kwconf_flat".as_ptr(), m_doc: c"Experimental KWConf flat token scanner".as_ptr(),
    m_size: 0, m_methods: addr_of_mut!(METHODS).cast(), m_slots: addr_of_mut!(SLOTS).cast(),
    m_traverse: None, m_clear: None, m_free: None,
};
#[no_mangle]
pub unsafe extern "C" fn PyInit__kwconf_flat() -> Obj {
    f::PyModuleDef_Init(addr_of_mut!(MODULE))
}
