*KEYWORD
$ matfit tape impact model: generated parts (recipe only)
*NODE
$#   nid               x               y               z      tc      rc
90000001          -10.01        10.00273         8.39727       0       0
90000002          -10.01        10.00273        10.39727       0       0
90000003          -10.01        10.00273        12.39727       0       0
$ ... 28105 lines ...
90028109            24.9        33.77263        33.05334       0       0
*ELEMENT_SOLID
$#   eid     pid      n1      n2      n3      n4      n5      n6      n7      n8
90000001 90000019000000190000032900000339000000290000187900002189000021990000188
90000002 90000019000000290000033900000349000000390000188900002199000022090000189
90000003 90000019000000390000034900000359000000490000189900002209000022190000190
$ ... 22648 lines ...
90022652 90000069002730890027372900273099002724590028045900281099002804690027982
*SECTION_SOLID
$#   secid    elform       aet
   9000001         1         0
   9000002        19         0
*HOURGLASS
$#    hgid       ihq        qm       ibq        q1        q2    qb/vdc        qw
   9000101         6       1.0         0       1.5      0.06       0.1       0.1
*PART
$# title
support_left
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
   9000001   9000001   9000101         0         0         0         0         0
$# title
support_right
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
   9000002   9000001   9000102         0         0         0         0         0
$# title
jig_plate
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
   9000003   9000001   9000103         0   9000101         0         0         0
$# title
panel
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
   9000004   9000001   9000001         0   9000101         0         0         0
$# title
tape
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
   9000005   9000002   9000002         0         0         0         0         0
$# title
tip
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
   9000006   9000001   9000104         0         0         0         0         0
*MAT_ELASTIC_TITLE
matfit_support_left
$#     mid        ro         e        pr        da        db         k
   9000101   7.85e-9  210000.0       0.3       0.0       0.0       0.0
*MAT_ELASTIC_TITLE
matfit_support_right
$#     mid        ro         e        pr        da        db         k
   9000102   7.85e-9  210000.0       0.3       0.0       0.0       0.0
*MAT_ELASTIC_TITLE
matfit_jig_plate
$#     mid        ro         e        pr        da        db         k
   9000103   7.85e-9  210000.0       0.3       0.0       0.0       0.0
*SET_PART_LIST
$# rig_mount
$#     sid       da1       da2       da3       da4    solver
   9000009       0.0       0.0       0.0       0.0
$#    pid1      pid2      pid3      pid4      pid5      pid6      pid7      pid8
     10011
*SET_SEGMENT
$# support_bottom
$#     sid       da1       da2       da3       da4    solver
   9000001       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
  90000001  90000002  90000033  90000032
  90000002  90000003  90000034  90000033
  90000003  90000004  90000035  90000034
$ ... 296 lines ...
  90001828  90001829  90001860  90001859
*SET_SEGMENT
$# support_top
$#     sid       da1       da2       da3       da4    solver
   9000002       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
  90001489  90001520  90001521  90001490
  90001490  90001521  90001522  90001491
  90001491  90001522  90001523  90001492
$ ... 296 lines ...
  90003316  90003347  90003348  90003317
*SET_SEGMENT
$# plate_seat
$#     sid       da1       da2       da3       da4    solver
   9000003       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
  90003829  90003878  90003879  90003830
  90003830  90003879  90003880  90003831
  90003831  90003880  90003881  90003832
$ ... 654 lines ...
  90005395  90005444  90005445  90005396
*SET_SEGMENT
$# plate_bottom
$#     sid       da1       da2       da3       da4    solver
   9000004       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
  90003829  90003878  90003879  90003830
  90003830  90003879  90003880  90003831
  90003831  90003880  90003881  90003832
$ ... 1964 lines ...
  90005395  90005444  90005445  90005396
*SET_SEGMENT
$# panel_top
$#     sid       da1       da2       da3       da4    solver
   9000005       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
  90014620  90014621  90014652  90014651
  90014621  90014622  90014653  90014652
  90014622  90014623  90014654  90014653
$ ... 896 lines ...
  90015548  90015549  90015580  90015579
*SET_SEGMENT
$# tip_front
$#     sid       da1       da2       da3       da4    solver
   9000006       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
  90015598  90015599  90015582  90015581
  90015599  90015600  90015583  90015582
  90015600  90015601  90015584  90015583
$ ... 700 lines ...
  90016190  90016254  90016317  90016253
*SET_PART_LIST
$# sensor_section
$#     sid       da1       da2       da3       da4    solver
   9000010       0.0       0.0       0.0       0.0
$#    pid1      pid2      pid3      pid4      pid5      pid6      pid7      pid8
   6534840
*DATABASE_CROSS_SECTION_PLANE_ID
$#    csid  title
         1matfit_sensor_section
$#    psid       xct       yct       zct       xch       ych       zch
   9000010    -37.13   39.9987   40.2672    -36.13   39.9987   40.2672
$#    xhev      yhev      zhev      lenl      lenm        id     itype
    -37.13   41.9987   43.2672       0.0       0.0         0         0
*DATABASE_HISTORY_NODE
$#     id1       id2       id3       id4       id5       id6       id7       id8
  90027517  90015088  90003586  90015112  90003591  90014728  90003421  90015472
  90003756
*CONTACT_TIED_SURFACE_TO_SURFACE_ID
$#     cid  title
      9001matfit_support_mount
$#    ssid      msid     sstyp     mstyp    sboxid    mboxid       spr       mpr
   9000001   9000009         0         2         0         0         0         0
$#      fs        fd        dc        vc       vdc    penchk        bt        dt
       0.0       0.0       0.0       0.0       0.0         0       0.0       0.0
$#     sfs       sfm       sst       mst      sfst      sfmt       fsf       vsf
       1.0       1.0       0.0       0.0       1.0       1.0       1.0       1.0
*CONTACT_TIED_SURFACE_TO_SURFACE_ID
$#     cid  title
      9002matfit_plate_support
$#    ssid      msid     sstyp     mstyp    sboxid    mboxid       spr       mpr
   9000003   9000002         0         0         0         0         0         0
$#      fs        fd        dc        vc       vdc    penchk        bt        dt
       0.0       0.0       0.0       0.0       0.0         0       0.0       0.0
$#     sfs       sfm       sst       mst      sfst      sfmt       fsf       vsf
       1.0       1.0       0.0       0.0       1.0       1.0       1.0       1.0
*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID
$#     cid  title
      9003matfit_tip_target
$#    ssid      msid     sstyp     mstyp    sboxid    mboxid       spr       mpr
   9000006   9000005         0         0         0         0         0         0
$#      fs        fd        dc        vc       vdc    penchk        bt        dt
       0.0       0.0       0.0       0.0       0.0         0       0.0       0.0
$#     sfs       sfm       sst       mst      sfst      sfmt       fsf       vsf
       1.0       1.0       0.0       0.0       1.0       1.0       1.0       1.0
*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID
$#     cid  title
      9004matfit_panel_plate
$#    ssid      msid     sstyp     mstyp    sboxid    mboxid       spr       mpr
   9000005   9000004         0         0         0         0         0         0
$#      fs        fd        dc        vc       vdc    penchk        bt        dt
       0.0       0.0       0.0       0.0       0.0         0       0.0       0.0
$#     sfs       sfm       sst       mst      sfst      sfmt       fsf       vsf
       1.0       1.0       0.0       0.0       1.0       1.0       1.0       1.0
*END
$ sha256 40b85d649508195cc981bffd7ffeb31a65e8d43ff2cc397b41f478e2440c3905
