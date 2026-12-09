"""Writing analysis results (#196 spec section 2): one test per row of the outcome table."""

from datetime import timedelta

from dcim.models import Cable, RearPort
from django.test import TestCase
from django.utils import timezone

from netbox_fms.choices import FiberCircuitStatusChoices, PathAnomalyKindChoices, PathEndKindChoices
from netbox_fms.models import (
    FiberCable,
    FiberCableType,
    FiberCircuit,
    FiberStrand,
    FiberStrandPath,
    FiberStrandPathViaCable,
    PathAnomaly,
)
from netbox_fms.path_analysis import (
    device_ids_on_paths,
    path_ids_through_devices,
    replace_anomalies,
    try_analysis_lock,
    write_results,
)
from netbox_fms.path_graph import OPEN_CABLE_END, Anomaly, Chain, ChainEnd, route_key_for
from netbox_fms.services import create_closure_cable
from tests.conftest import (
    analyzed_path,
    assign_strand_path,
    connect_front_ports,
    make_closure_pair,
    make_front_port,
    make_infra,
    make_patched_route,
    saves_seen,
)

TERMINATED = ChainEnd(None, PathEndKindChoices.TERMINATED, "")


def strand_chain(*strands, end_a=OPEN_CABLE_END, end_b=OPEN_CABLE_END):
    return Chain([("strand", s.pk) for s in strands], end_a, end_b, [s.fiber_cable.cable_id for s in strands])


class WriterCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        _site, mfr, _dt, _role = make_infra("WR")
        fct = FiberCableType.objects.create(manufacturer=mfr, model="WR-3", strand_count=3, construction="tight_buffer")
        cls.cable = Cable.objects.create()
        cls.fc = FiberCable.objects.create(cable=cls.cable, fiber_cable_type=fct)
        cls.s1, cls.s2, cls.s3 = list(cls.fc.fiber_strands.order_by("position"))
        cls.other_cable = Cable.objects.create()
        cls.other_fc = FiberCable.objects.create(cable=cls.other_cable, fiber_cable_type=fct)
        cls.t1, cls.t2, cls.t3 = list(cls.other_fc.fiber_strands.order_by("position"))
        cls.now = timezone.now()

    def store(self, chain):
        stats = write_results([chain], FiberStrandPath.objects.none(), computed_at=self.now - timedelta(hours=1))
        assert stats.paths_created == 1
        return FiberStrandPath.objects.latest("pk")

    @staticmethod
    def stored():
        return FiberStrandPath.objects.prefetch_related("hops")


class TestWriteOutcomes(WriterCase):
    def test_new_chain_creates_a_path_with_its_hops_and_derived_fields(self):
        chain = strand_chain(self.s1, self.t1, end_a=TERMINATED, end_b=OPEN_CABLE_END)
        stats = write_results([chain], self.stored(), computed_at=self.now)
        path = FiberStrandPath.objects.get()
        assert stats.paths_created == 1
        assert path.hop_refs() == [("strand", self.s1.pk), ("strand", self.t1.pk)]
        assert path.completeness == "terminated_open"
        assert path.route_key == route_key_for([self.cable.pk, self.other_cable.pk])
        assert (path.end_a_kind, path.end_b_kind, path.end_b_reason) == ("terminated", "open", "cable_end")
        assert path.computed_at == self.now

    def test_identical_hops_only_bump_computed_at(self):
        path = self.store(strand_chain(self.s1, self.s2))
        hop_pks = list(path.hops.values_list("pk", flat=True))
        stats = write_results([strand_chain(self.s1, self.s2)], self.stored(), computed_at=self.now)
        path.refresh_from_db()
        assert (stats.paths_updated, stats.paths_created, stats.paths_deleted) == (0, 0, 0)
        assert path.computed_at == self.now
        assert list(path.hops.values_list("pk", flat=True)) == hop_pks

    def test_defective_flip_rewrites_the_path(self):
        """A fault opening or resolving on an unchanged route must rewrite the path (#198)."""
        path = self.store(strand_chain(self.s1, self.s2))
        chain = strand_chain(self.s1, self.s2)
        chain.is_defective = True
        stats = write_results([chain], self.stored(), computed_at=self.now)
        path.refresh_from_db()
        assert stats.paths_updated == 1
        assert path.is_defective is True
        stats = write_results([strand_chain(self.s1, self.s2)], self.stored(), computed_at=self.now)
        path.refresh_from_db()
        assert stats.paths_updated == 1
        assert path.is_defective is False

    def test_reversed_chain_is_oriented_to_the_stored_path_and_not_rewritten(self):
        path = self.store(strand_chain(self.s1, self.s2, self.s3))
        hop_pks = list(path.hops.values_list("pk", flat=True))
        stats = write_results([strand_chain(self.s3, self.s2, self.s1)], self.stored(), computed_at=self.now)
        assert stats.paths_updated == 0
        assert list(path.hops.values_list("pk", flat=True)) == hop_pks

    def test_changed_hops_are_rewritten_in_place(self):
        path = self.store(strand_chain(self.s1, self.s2))
        old_hop_pks = set(path.hops.values_list("pk", flat=True))
        stats = write_results(
            [strand_chain(self.s1, self.s2, self.t1, end_b=TERMINATED)], self.stored(), computed_at=self.now
        )
        path.refresh_from_db()
        assert stats.paths_updated == 1
        assert path.hop_refs() == [("strand", self.s1.pk), ("strand", self.s2.pk), ("strand", self.t1.pk)]
        assert set(path.hops.values_list("pk", flat=True)).isdisjoint(old_hop_pks)
        assert path.completeness == "terminated_open"
        assert path.end_b_kind == "terminated"

    def test_extension_at_the_a_end_rewrites_the_existing_path(self):
        path = self.store(strand_chain(self.s2, self.s3))
        stats = write_results([strand_chain(self.s1, self.s2, self.s3)], self.stored(), computed_at=self.now)
        assert (stats.paths_updated, stats.paths_created, stats.paths_deleted) == (1, 0, 0)
        assert FiberStrandPath.objects.get().pk == path.pk

    def test_cut_keeps_the_chain_holding_the_old_first_strand(self):
        path = self.store(strand_chain(self.s1, self.s2, self.s3))
        stats = write_results(
            [strand_chain(self.s3), strand_chain(self.s1, self.s2)], self.stored(), computed_at=self.now
        )
        assert (stats.paths_updated, stats.paths_created) == (1, 1)
        path.refresh_from_db()
        assert path.hop_refs() == [("strand", self.s1.pk), ("strand", self.s2.pk)]
        new_path = FiberStrandPath.objects.exclude(pk=path.pk).get()
        assert new_path.hop_refs() == [("strand", self.s3.pk)]

    def test_cut_whose_old_first_strand_is_in_no_chain_keeps_the_first_chain(self):
        path = self.store(strand_chain(self.s1, self.s2, self.s3))
        write_results([strand_chain(self.s2), strand_chain(self.s3)], self.stored(), computed_at=self.now)
        path.refresh_from_db()
        assert path.hop_refs() == [("strand", self.s2.pk)]
        assert FiberStrandPath.objects.count() == 2

    def test_stored_path_without_hops_is_lost(self):
        path = self.store(strand_chain(self.s1))
        FiberStrand.objects.filter(pk=self.s1.pk).delete()  # cascades the hop away
        stats = write_results([], self.stored(), computed_at=self.now)
        assert stats.paths_deleted == 1
        assert not FiberStrandPath.objects.filter(pk=path.pk).exists()

    def test_path_with_every_strand_gone_is_deleted(self):
        self.store(strand_chain(self.s1))
        stats = write_results([], self.stored(), computed_at=self.now)
        assert stats.paths_deleted == 1
        assert not FiberStrandPath.objects.exists()

    def test_strandless_chain_matches_on_first_or_last_hop(self):
        plain = Chain(
            [("cable", self.cable.pk), ("cable", self.other_cable.pk)],
            TERMINATED,
            TERMINATED,
            [self.cable.pk, self.other_cable.pk],
        )
        path = self.store(plain)
        stats = write_results([plain.reversed()], self.stored(), computed_at=self.now)
        assert (stats.paths_updated, stats.paths_created, stats.paths_deleted) == (0, 0, 0)
        assert FiberStrandPath.objects.get().pk == path.pk

    def test_reversed_and_changed_chain_keeps_the_stored_orientation(self):
        path = self.store(strand_chain(self.s2, self.s3, end_a=TERMINATED, end_b=OPEN_CABLE_END))
        write_results(
            [strand_chain(self.s3, self.s2, self.s1, end_a=OPEN_CABLE_END, end_b=TERMINATED)],
            self.stored(),
            computed_at=self.now,
        )
        path.refresh_from_db()
        assert path.hop_refs() == [("strand", self.s1.pk), ("strand", self.s2.pk), ("strand", self.s3.pk)]
        assert (path.end_a_kind, path.end_b_kind) == ("terminated", "open")

    def test_strand_chain_with_no_stored_strand_is_new_even_if_it_shares_a_cable_hop(self):
        self.store(
            Chain([("cable", self.cable.pk), ("strand", self.s1.pk)], OPEN_CABLE_END, OPEN_CABLE_END, [self.cable.pk])
        )
        chain = Chain(
            [("strand", self.t1.pk), ("cable", self.cable.pk)], OPEN_CABLE_END, OPEN_CABLE_END, [self.cable.pk]
        )
        FiberStrand.objects.filter(pk=self.s1.pk).delete()
        stats = write_results([chain], self.stored(), computed_at=self.now)
        assert (stats.paths_updated, stats.paths_created, stats.paths_deleted) == (0, 1, 1)

    def test_summary_names_every_counter(self):
        stats = write_results([strand_chain(self.s1)], self.stored(), computed_at=self.now)
        assert stats.summary() == (
            "devices=0 paths_created=1 paths_updated=0 paths_deleted=0 assignments_broken=0 assignments_authorized=0"
        )


class TestAnomalyRows(WriterCase):
    def test_rows_of_the_analyzed_area_are_replaced_and_others_kept(self):
        pair = make_closure_pair("WRA")
        fct = self.fc.fiber_cable_type
        fc, _ = create_closure_cable(device_a=pair.dev_a, device_b=pair.dev_b, fiber_cable_type=fct)
        landed = fc.fiber_strands.order_by("position").first()
        replace_anomalies(
            [
                Anomaly(PathAnomalyKindChoices.LOOP, strand_id=landed.pk),
                Anomaly(PathAnomalyKindChoices.LOOP, strand_id=self.s1.pk),
            ]
        )
        assert PathAnomaly.objects.count() == 2
        replace_anomalies(
            [Anomaly(PathAnomalyKindChoices.DANGLING_REFERENCE, front_port_id=landed.front_port_a_id)],
            device_ids=[pair.dev_a.pk],
        )
        assert sorted(PathAnomaly.objects.values_list("kind", "strand_id", "front_port_id"), key=repr) == sorted(
            [("loop", self.s1.pk, None), ("dangling_reference", None, landed.front_port_a_id)], key=repr
        )
        replace_anomalies([])
        assert not PathAnomaly.objects.exists()


class TestPathDeviceLookups(WriterCase):
    def test_paths_are_found_through_strand_ports_cable_terminations_and_end_ports(self):
        pair = make_closure_pair("WRL")
        fct = self.fc.fiber_cable_type
        fc, _ = create_closure_cable(device_a=pair.dev_a, device_b=pair.dev_b, fiber_cable_type=fct)
        landed = fc.fiber_strands.order_by("position").first()
        by_strand = self.store(strand_chain(landed))
        plain_cable = Cable.objects.create(
            a_terminations=[RearPort.objects.create(device=pair.dev_a, name="WRL-RP", type="splice", positions=2)]
        )
        by_cable = self.store(Chain([("cable", plain_cable.pk)], OPEN_CABLE_END, OPEN_CABLE_END, [plain_cable.pk]))
        by_end = self.store(
            Chain(
                [("strand", self.s1.pk)],
                ChainEnd(landed.front_port_b_id, "terminated"),
                OPEN_CABLE_END,
                [self.cable.pk],
            )
        )
        assert path_ids_through_devices([pair.dev_a.pk]) == {by_strand.pk, by_cable.pk}
        assert path_ids_through_devices([pair.dev_b.pk]) == {by_strand.pk, by_end.pk}
        assert path_ids_through_devices([]) == set()
        assert device_ids_on_paths() == {pair.dev_a.pk, pair.dev_b.pk}
        assert device_ids_on_paths([pair.dev_b.pk, 999_999]) == {pair.dev_b.pk}


class TestViaCableRows(TestCase):
    """The via-cable index is written beside the hops and never moves an assignment (#241)."""

    @classmethod
    def setUpTestData(cls):
        cls.rig = make_patched_route("WRV")
        cls.path = analyzed_path(cls.rig.strand)
        cls.circuit = FiberCircuit.objects.create(name="WRV-C", strand_count=1, status=FiberCircuitStatusChoices.ACTIVE)
        cls.assignment = assign_strand_path(cls.circuit, cls.path)

    def via(self):
        return set(FiberStrandPathViaCable.objects.filter(path=self.path).values_list("cable_id", flat=True))

    def reconcile_untouched(self):
        """Reconcile; the path keeps its hops and its assignment is neither broken nor saved."""
        from netbox_fms.models import FiberCircuitPath
        from netbox_fms.path_analysis import run_reconcile

        hops = self.path.hop_refs()
        with saves_seen(FiberCircuitPath, FiberCircuit) as saved:
            stats = run_reconcile()
        assert (stats.paths_created, stats.paths_updated, stats.paths_deleted) == (0, 0, 0)
        assert FiberStrandPath.objects.get(pk=self.path.pk).hop_refs() == hops
        assert saved == []
        self.assignment.refresh_from_db()
        assert self.assignment.is_broken is False

    def test_a_new_path_gets_its_via_rows(self):
        row = FiberStrandPathViaCable.objects.get(path=self.path)
        assert (row.cable_id, row.front_port_a_id, row.front_port_b_id) == (
            self.rig.patch.pk,
            self.rig.a1.pk,
            self.rig.b1.pk,
        )
        assert self.path.via_refs() == {(self.rig.patch.pk, self.rig.a1.pk, self.rig.b1.pk)}

    def test_a_path_stored_before_the_index_existed_is_filled_without_touching_its_assignment(self):
        FiberStrandPathViaCable.objects.all().delete()
        self.reconcile_untouched()
        assert self.via() == {self.rig.patch.pk}

    def test_a_patch_cord_remade_between_the_same_ports_rewrites_the_via_row_only(self):
        from netbox_fms.signals import fms_protection_bypass

        with fms_protection_bypass():
            self.rig.patch.delete()
        remade = connect_front_ports(self.rig.b1, self.rig.a1)
        self.reconcile_untouched()
        assert self.via() == {remade.pk}

    def test_a_lost_assigned_path_keeps_no_via_rows(self):
        stored = FiberStrandPath.objects.filter(pk=self.path.pk).prefetch_related("hops", "via_cables")
        stats = write_results([], stored, computed_at=timezone.now())
        assert stats.paths_deleted == 0
        assert FiberStrandPath.objects.filter(pk=self.path.pk).exists()
        assert self.via() == set()

    def test_a_panel_that_only_a_via_port_sits_on_leads_to_the_path(self):
        rig = make_patched_route("WRVF", far_trunk=False)
        path = analyzed_path(rig.strand)
        assert path.end_b_port_id is None
        assert path_ids_through_devices([rig.dev_b.pk]) == {path.pk}
        assert rig.dev_b.pk in device_ids_on_paths()


class TestViaCableWithSeveralTerminations(TestCase):
    """A front-to-front cable that lands on several ports gives a path more than one via row (#241)."""

    def test_a_path_through_both_legs_of_one_cable_is_stored_and_protects_every_port(self):
        from dcim.models import CableTermination
        from django.contrib.contenttypes.models import ContentType

        from netbox_fms.services import protecting_assignments

        pair = make_closure_pair("WRY")
        fct = FiberCableType.objects.create(
            manufacturer=pair.mfr, model="WRY-2", strand_count=2, construction="tight_buffer"
        )
        fiber_cable, _ = create_closure_cable(device_a=pair.dev_a, device_b=pair.dev_b, fiber_cable_type=fct)
        first, second = fiber_cable.fiber_strands.order_by("position")
        common = make_front_port(pair.dev_b, "WRY-common")
        fp_ct = ContentType.objects.get_for_model(common)
        y_cable = Cable.objects.create()
        for end, port in (("A", common), ("B", first.front_port_b), ("B", second.front_port_b)):
            CableTermination.objects.create(
                cable=y_cable, cable_end=end, termination_type=fp_ct, termination_id=port.pk
            )

        path = analyzed_path(first)

        assert path.via_refs() == {
            (y_cable.pk, common.pk, first.front_port_b_id),
            (y_cable.pk, common.pk, second.front_port_b_id),
        }
        circuit = FiberCircuit.objects.create(name="WRY-C", strand_count=1, status=FiberCircuitStatusChoices.ACTIVE)
        assignment = assign_strand_path(circuit, path)
        for port_id in (common.pk, first.front_port_b_id, second.front_port_b_id):
            assert list(protecting_assignments("front_port", [port_id])) == [assignment]


class TestAnalysisLock(WriterCase):
    def test_lock_is_granted(self):
        assert try_analysis_lock() is True
