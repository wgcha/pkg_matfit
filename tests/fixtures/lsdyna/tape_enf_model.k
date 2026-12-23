*KEYWORD
$ matfit tape enf model (half width, symmetry plane y = 0)
*NODE
$#   nid               x               y               z      tc      rc
       1             0.0             0.0             0.0       0       0
       2             1.0             0.0             0.0       0       0
       3             2.0             0.0             0.0       0       0
$ ... 7090 lines ...
    7094            65.0            15.0            11.2       0       0
*ELEMENT_SOLID
$#   eid     pid      n1      n2      n3      n4      n5      n6      n7      n8
       1       1       1       2     123     122     969     970    1091    1090
       2       1       2       3     124     123     970     971    1092    1091
       3       1       3       4     125     124     971     972    1093    1092
$ ... 4580 lines ...
    4584     103    7042    7043    7060    7059    7076    7077    7094    7093
*SECTION_SOLID
$#   secid    elform       aet
         1         1         0
         2        19         0
*HOURGLASS
$#    hgid       ihq        qm       ibq        q1        q2    qb/vdc        qw
         1         6       1.0         0       1.5      0.06       0.1       0.1
*PART
$# title
arm_lower
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
         1         1         1         0         1         0         0         0
$# title
tape
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
         2         2         2         0         0         0         0         0
$# title
arm_upper
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
         3         1         1         0         1         0         0         0
$# title
insert
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
         4         1      1101         0         1         0         0         0
$# title
support_left
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
       101         1      1001         0         0         0         0         0
$# title
support_right
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
       102         1      1002         0         0         0         0         0
$# title
punch
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
       103         1      1003         0         0         0         0         0
*MAT_ELASTIC
$# insert film
$#     mid        ro         e        pr        da        db         k
      1101    2.2e-9     500.0       0.4       0.0       0.0       0.0
*MAT_RIGID
$# support_left
$#     mid        ro         e        pr         n    couple         m     alias
      1001   7.85e-9  210000.0       0.3       0.0       0.0       0.0
$#     cmo      con1      con2
       1.0       7.0       7.0
$#  lco_a1        a2        a3        v1        v2        v3
       0.0       0.0       0.0       0.0       0.0       0.0
*MAT_RIGID
$# support_right
$#     mid        ro         e        pr         n    couple         m     alias
      1002   7.85e-9  210000.0       0.3       0.0       0.0       0.0
$#     cmo      con1      con2
       1.0       7.0       7.0
$#  lco_a1        a2        a3        v1        v2        v3
       0.0       0.0       0.0       0.0       0.0       0.0
*MAT_RIGID
$# punch
$#     mid        ro         e        pr         n    couple         m     alias
      1003   7.85e-9  210000.0       0.3       0.0       0.0       0.0
$#     cmo      con1      con2
       1.0       4.0       7.0
$#  lco_a1        a2        a3        v1        v2        v3
       0.0       0.0       0.0       0.0       0.0       0.0
*SET_SEGMENT
$# specimen_top
$#     sid       da1       da2       da3       da4    solver
         1       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
      5209      5210      5331      5330
      5210      5211      5332      5331
      5211      5212      5333      5332
$ ... 836 lines ...
      6054      6055      6176      6175
*SET_SEGMENT
$# specimen_bottom
$#     sid       da1       da2       da3       da4    solver
         2       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
         1       122       123         2
         2       123       124         3
         3       124       125         4
$ ... 836 lines ...
       846       967       968       847
*SET_SEGMENT
$# crack_upper
$#     sid       da1       da2       da3       da4    solver
         3       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
      3881      3926      3927      3882
      3882      3927      3928      3883
      3883      3928      3929      3884
$ ... 836 lines ...
      3435      3511      3512      3436
*SET_SEGMENT
$# crack_lower
$#     sid       da1       da2       da3       da4    solver
         4       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
      3513      3514      3560      3559
      3514      3515      3561      3560
      3515      3516      3562      3561
$ ... 836 lines ...
      2782      2783      2904      2903
*SET_SEGMENT
$# support_left_surface
$#     sid       da1       da2       da3       da4    solver
        11       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
      6194      6195      6229      6228
      6195      6196      6230      6229
      6196      6197      6231      6230
$ ... 124 lines ...
      6447      6448      6482      6481
*SET_SEGMENT
$# support_right_surface
$#     sid       da1       da2       da3       da4    solver
        12       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
      6500      6501      6535      6534
      6501      6502      6536      6535
      6502      6503      6537      6536
$ ... 124 lines ...
      6753      6754      6788      6787
*SET_SEGMENT
$# punch_surface
$#     sid       da1       da2       da3       da4    solver
        13       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
      6840      6841      6807      6806
      6841      6842      6808      6807
      6842      6843      6809      6808
$ ... 124 lines ...
      7093      7094      7060      7059
*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID
$#     cid  title
         1support_left
$#    ssid      msid     sstyp     mstyp    sboxid    mboxid       spr       mpr
        11         2         0         0         0         0         0         0
$#      fs        fd        dc        vc       vdc    penchk        bt        dt
       0.0       0.0       0.0       0.0       0.0         0       0.0       0.0
$#     sfs       sfm       sst       mst      sfst      sfmt       fsf       vsf
       1.0       1.0       0.0       0.0       1.0       1.0       1.0       1.0
*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID
$#     cid  title
         2support_right
$#    ssid      msid     sstyp     mstyp    sboxid    mboxid       spr       mpr
        12         2         0         0         0         0         0         0
$#      fs        fd        dc        vc       vdc    penchk        bt        dt
       0.0       0.0       0.0       0.0       0.0         0       0.0       0.0
$#     sfs       sfm       sst       mst      sfst      sfmt       fsf       vsf
       1.0       1.0       0.0       0.0       1.0       1.0       1.0       1.0
*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID
$#     cid  title
         3punch
$#    ssid      msid     sstyp     mstyp    sboxid    mboxid       spr       mpr
        13         1         0         0         0         0         0         0
$#      fs        fd        dc        vc       vdc    penchk        bt        dt
       0.0       0.0       0.0       0.0       0.0         0       0.0       0.0
$#     sfs       sfm       sst       mst      sfst      sfmt       fsf       vsf
       1.0       1.0       0.0       0.0       1.0       1.0       1.0       1.0
*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID
$#     cid  title
         4crack_faces
$#    ssid      msid     sstyp     mstyp    sboxid    mboxid       spr       mpr
         3         4         0         0         0         0         0         0
$#      fs        fd        dc        vc       vdc    penchk        bt        dt
       0.0       0.0       0.0       0.0       0.0         0       0.0       0.0
$#     sfs       sfm       sst       mst      sfst      sfmt       fsf       vsf
       1.0       1.0       0.0       0.0       1.0       1.0       1.0       1.0
*BOUNDARY_SPC_NODE
$#     nid       cid      dofx      dofy      dofz     dofrx     dofry     dofrz
         1         0         0         1         0         0         0         0
         2         0         0         1         0         0         0         0
         3         0         0         1         0         0         0         0
$ ... 775 lines ...
      6116         0         1         0         0         0         0         0
*END
$ sha256 7067d8c5d1789009039adbc44c24bf45cb9f110d0dcc3e1e1401e3a91cd6177a
