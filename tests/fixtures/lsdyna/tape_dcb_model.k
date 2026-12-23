*KEYWORD
$ matfit tape dcb model (half width, symmetry plane y = 0)
*NODE
$#   nid               x               y               z      tc      rc
       1             0.0             0.0           -12.0       0       0
       2             1.0             0.0           -12.0       0       0
       3             2.0             0.0           -12.0       0       0
$ ... 9260 lines ...
    9264            20.0            12.5            18.2       0       0
*ELEMENT_SOLID
$#   eid     pid      n1      n2      n3      n4      n5      n6      n7      n8
       1     101       1       2      23      22     169     170     191     190
       2     101       2       3      24      23     170     171     192     191
       3     101       3       4      25      24     171     172     193     192
$ ... 6506 lines ...
    6510     102    9074    9075    9096    9095    9242    9243    9264    9263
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
block_lower
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
       101         1      1001         0         1         0         0         0
$# title
block_upper
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
       102         1      1002         0         1         0         0         0
*MAT_ELASTIC
$# block_lower steel
$#     mid        ro         e        pr        da        db         k
      1001   7.85e-9  210000.0       0.3       0.0       0.0       0.0
*MAT_ELASTIC
$# block_upper steel
$#     mid        ro         e        pr        da        db         k
      1002   7.85e-9  210000.0       0.3       0.0       0.0       0.0
*SET_NODE_LIST
$# pin_upper
$#     sid       da1       da2       da3       da4    solver
       202       0.0       0.0       0.0       0.0
$#    nid1      nid2      nid3      nid4      nid5      nid6      nid7      nid8
      8603      8624      8645      8666      8687      8708      8729      8750
*SET_NODE_LIST
$# pin_lower
$#     sid       da1       da2       da3       da4    solver
       203       0.0       0.0       0.0       0.0
$#    nid1      nid2      nid3      nid4      nid5      nid6      nid7      nid8
       515       536       557       578       599       620       641       662
*SET_PART_LIST
$# load block
$#     sid       da1       da2       da3       da4    solver
         1       0.0       0.0       0.0       0.0
$#    pid1      pid2      pid3      pid4      pid5      pid6      pid7      pid8
       102
*BOUNDARY_SPC_NODE
$#     nid       cid      dofx      dofy      dofz     dofrx     dofry     dofrz
         1         0         0         1         0         0         0         0
         2         0         0         1         0         0         0         0
         3         0         0         1         0         0         0         0
$ ... 1168 lines ...
      9117         0         0         1         0         0         0         0
*END
$ sha256 18fdb8fb72a35beb5545a0d0c26b214bf8df1d88ddfaea3c5733a178c80d2ea2
