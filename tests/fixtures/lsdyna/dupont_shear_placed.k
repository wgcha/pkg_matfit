*KEYWORD
$ matfit tape shear model: generated parts (recipe only)
*NODE
$#   nid               x               y               z      tc      rc
90000001          -10.01         7.50273         1.79727       0       0
90000002          -10.01         7.50273         3.79727       0       0
90000003          -10.01         7.50273         5.79727       0       0
$ ... 28729 lines ...
90028733            59.0        34.87263        32.05334       0       0
*ELEMENT_SOLID
$#   eid     pid      n1      n2      n3      n4      n5      n6      n7      n8
90000001 90000019000000190000017900000189000000290000145900001619000016290000146
90000002 90000019000000290000018900000199000000390000146900001629000016390000147
90000003 90000019000000390000019900000209000000490000147900001639000016490000148
$ ... 23455 lines ...
90023459 90000069002793290027996900279339002786990028669900287339002867090028606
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
  90000001  90000002  90000018  90000017
  90000002  90000003  90000019  90000018
  90000003  90000004  90000020  90000019
$ ... 236 lines ...
  90003007  90003008  90003024  90003023
*SET_SEGMENT
$# support_front
$#     sid       da1       da2       da3       da4    solver
   9000002       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
  90000016  90000160  90000176  90000032
  90000032  90000176  90000192  90000048
  90000048  90000192  90000208  90000064
$ ... 300 lines ...
  90005600  90005744  90005760  90005616
*SET_SEGMENT
$# plate_seat
$#     sid       da1       da2       da3       da4    solver
   9000003       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
  90010522  90010523  90010573  90010572
  90010523  90010524  90010574  90010573
  90010524  90010525  90010575  90010574
$ ... 518 lines ...
  90011907  90011908  90011958  90011957
*SET_SEGMENT
$# plate_front
$#     sid       da1       da2       da3       da4    solver
   9000004       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
  90006121  90006171  90006172  90006122
  90006122  90006172  90006173  90006123
  90006123  90006173  90006174  90006124
$ ... 1484 lines ...
  90007296  90007346  90007347  90007297
*SET_SEGMENT
$# panel_back
$#     sid       da1       da2       da3       da4    solver
   9000005       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
  90015181  90015182  90015214  90015213
  90015182  90015183  90015215  90015214
  90015183  90015184  90015216  90015215
$ ... 957 lines ...
  90016171  90016172  90016204  90016203
*SET_SEGMENT
$# tip_front
$#     sid       da1       da2       da3       da4    solver
   9000006       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
  90016222  90016223  90016206  90016205
  90016223  90016224  90016207  90016206
  90016224  90016225  90016208  90016207
$ ... 700 lines ...
  90016814  90016878  90016941  90016877
*SET_SEGMENT
$# panel_edge
$#     sid       da1       da2       da3       da4    solver
   9000011       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
  90013101  90014125  90014126  90013102
  90013102  90014126  90014127  90013103
  90013103  90014127  90014128  90013104
$ ... 89 lines ...
  90015179  90016203  90016204  90015180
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
  90028141  90015571  90005938  90015589  90005943  90015292  90005818  90015868
  90006063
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
   9000006   9000011         0         0         0         0         0         0
$#      fs        fd        dc        vc       vdc    penchk        bt        dt
       0.2       0.1       0.5       0.0       0.0         0       0.0       0.0
$#     sfs       sfm       sst       mst      sfst      sfmt       fsf       vsf
       1.0       1.0       0.0       0.0       1.0       1.0       1.0       1.0
*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID
$#     cid  title
      9004matfit_panel_plate
$#    ssid      msid     sstyp     mstyp    sboxid    mboxid       spr       mpr
   9000005   9000004         0         0         0         0         0         0
$#      fs        fd        dc        vc       vdc    penchk        bt        dt
       0.2       0.1       0.5       0.0       0.0         0       0.0       0.0
$#     sfs       sfm       sst       mst      sfst      sfmt       fsf       vsf
       1.0       1.0       0.0       0.0       1.0       1.0       1.0       1.0
*END
$ sha256 792cf5a3ac5028a8769228587fe420458655719c75e8d3f39f595551a29cd911
