# mypy: disable-error-code="operator, arg-type, attr-defined, misc, literal-required, import-untyped, assignment, var-annotated, dict-item, list-item, call-arg"


def test_inheritence():
    """
    Test that a inheriting from a dataconfig unions existing config options
    with new ones.
    """
    import ubelt as ub

    from kwconf import Config

    class Config1(Config):
        arg1 = 1
        arg2 = 2
        arg3 = 3

    class Config2(Config1):
        arg4 = 4
        arg5 = 5
        arg6 = 6

    class Config3(Config2):
        arg2 = 22
        arg3 = 33
        arg5 = 55

    c1 = Config1()
    c2 = Config2()
    c3 = Config3()
    text1 = 'c1 = {}'.format(ub.urepr(c1, nl=1))
    text2 = 'c2 = {}'.format(ub.urepr(c2, nl=1))
    text3 = 'c3 = {}'.format(ub.urepr(c3, nl=1))

    print(text1)
    print(text2)
    print(text3)
    assert text1 == ub.codeblock(
        """
        c1 = Config1(**{
            'arg1': 1,
            'arg2': 2,
            'arg3': 3,
        })
        """
    )
    assert text2 == ub.codeblock(
        """
        c2 = Config2(**{
            'arg1': 1,
            'arg2': 2,
            'arg3': 3,
            'arg4': 4,
            'arg5': 5,
            'arg6': 6,
        })
        """
    )
    assert text3 == ub.codeblock(
        """
        c3 = Config3(**{
            'arg1': 1,
            'arg2': 22,
            'arg3': 33,
            'arg4': 4,
            'arg5': 55,
            'arg6': 6,
        })
        """
    )


def test_multiple_inheritence():
    """
    Ensure that a class can inherit from multiple Configs and become the
    union of them.
    """
    from kwconf import Config

    class Fooable(Config):
        foo_arg1 = 1
        foo_arg2 = 2
        foobarg1 = 3
        foobarg2 = 4

    class Barable(Config):
        bar_arg1 = 'a'
        bar_arg2 = 'b'
        foobarg1 = 'c'
        foobarg2 = 'd'

    # Config's metaclass merges defaults even when the bases have conflicting
    # field types. Ellipsis is deliberately a new default in this runtime test.
    # pyrefly: ignore[inconsistent-inheritance]
    class Foobarable(Fooable, Barable):
        foo_arg2 = ...  # pyrefly: ignore[bad-override]
        bar_arg2 = ...  # pyrefly: ignore[bad-override]
        foobarg2 = ...  # pyrefly: ignore[bad-override]
        new_arg = 'NEW'

    config = Foobarable()
    import ubelt as ub

    text = ub.urepr(config, nl=1)
    print(text)
    assert text == ub.codeblock(
        """
        Foobarable(**{
            'bar_arg1': 'a',
            'bar_arg2': Ellipsis,
            'foobarg1': 3,
            'foobarg2': Ellipsis,
            'foo_arg1': 1,
            'foo_arg2': Ellipsis,
            'new_arg': 'NEW',
        })
        """
    )


def test_multiple_inheritence_diamond():
    """
    Test that diamond inheritence diagrams union options correctly.
    """
    from kwconf import Config

    class Base(Config):
        base_arg1 = 'B1'
        base_arg2 = 'B2'
        base_arg3 = 'B3'
        base_arg4 = 'B4'

    class Left(Base):
        left_arg1 = 'L1'
        left_arg2 = 'L2'
        base_arg2 = 'L_B2'

    class Right(Base):
        right_arg1 = 'R1'
        right_arg2 = 'R2'
        base_arg3 = 'R_B3'

    class Joined(Left, Right):
        left_arg2 = 'J1'
        right_arg2 = 'J2'
        base_arg4 = 'J3'

    config = Joined()
    import ubelt as ub

    text = ub.urepr(config, nl=1)
    print(text)
    assert text == ub.codeblock(
        """
        Joined(**{
            'base_arg1': 'B1',
            'base_arg2': 'L_B2',
            'base_arg3': 'B3',
            'base_arg4': 'J3',
            'right_arg1': 'R1',
            'right_arg2': 'J2',
            'left_arg1': 'L1',
            'left_arg2': 'J1',
        })
        """
    )


def test_annotation_override_does_not_mutate_base_template():
    """
    A subclass overriding only the annotation of an inherited field must not
    rewrite the base class's shared Value template (annotation processing
    used to set _annotation in place before copying).
    """
    import warnings

    import kwconf

    class Base(kwconf.Config):
        x: int = kwconf.Value(0)

    class Sub(Base):
        # This deliberately violates static override compatibility: the
        # regression checks that runtime annotation changes are isolated.
        # pyrefly: ignore[bad-override]
        x: str  # ty: ignore[incompatible-attribute-override]

    assert Base.__default__['x'] is not Sub.__default__['x']
    assert Base.__default__['x']._annotation is int
    assert Sub.__default__['x']._annotation is str

    # The base must still validate against int, not the subclass's str.
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        Base(x=5)


def test_annotation_does_not_mutate_user_typed_template():
    """
    Same guarantee for the branch where the user supplied an explicit type=
    (previously mutated without copying).
    """
    import kwconf

    template = kwconf.Value(0, type=int)

    class A(kwconf.Config):
        x: int = template

    assert getattr(template, '_annotation', None) is None
    assert A.__default__['x']._annotation is int
